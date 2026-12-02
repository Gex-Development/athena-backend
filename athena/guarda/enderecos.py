import re
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from urllib.parse import urljoin, urlsplit

import httpx

ROTULO = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
NOME = re.compile(rf"(?=.{{1,253}}\Z)(?:{ROTULO}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?")
SEM_DOMINIO = re.compile(ROTULO)
SO_NUMEROS = re.compile(r"(?:0x[0-9a-f]+|[0-9.]+)+")
FINAIS_INTERNOS = (".localhost", ".local", ".internal", ".home.arpa", ".localdomain")
REDES_PROIBIDAS: list[IPv4Network | IPv6Network] = [
    ip_network(rede)
    for rede in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "168.63.129.16/32",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "::ffff:0:0:0/96",
        "64:ff9b:1::/48",
        "2001::/32",
        "2001:db8::/32",
        "2002::/16",
        "fc00::/7",
        "fe80::/10",
        "fec0::/10",
        "ff00::/8",
    )
]
URL_INVALIDA = (httpx.InvalidURL, TypeError, ValueError)
NAT64 = ip_network("64:ff9b::/96")
COMPATIVEL = ip_network("::/96")
MENSAGENS = {
    "interno": (
        "Endereço não permitido: a Athena só abre páginas públicas da internet (nada de rede "
        "interna, localhost ou endereço da própria máquina)."
    ),
    "invalido": "Endereço inválido: informe a URL completa (https://…).",
    "esquema": "Só abro endereços http ou https.",
    "usuario": "Endereço com usuário e senha embutidos não é aceito.",
    "porta": "Só abro páginas nas portas padrão (80 e 443).",
}


class EnderecoRecusado(Exception):
    def __init__(self, codigo: str) -> None:
        super().__init__(MENSAGENS[codigo])
        self.codigo = codigo


def ipv4_embutido(ip: IPv6Address) -> IPv4Address | None:
    if ip.ipv4_mapped:
        return ip.ipv4_mapped
    if ip in NAT64 or (ip in COMPATIVEL and int(ip) > 1):
        return IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def ip_publico(texto: str) -> bool:
    try:
        ip = ip_address(texto)
    except ValueError:
        return False
    if isinstance(ip, IPv6Address):
        if ip.scope_id:
            return False
        if embutido := ipv4_embutido(ip):
            ip = embutido
    return not any(ip.version == rede.version and ip in rede for rede in REDES_PROIBIDAS)


def e_ip(texto: str) -> bool:
    try:
        ip_address(texto)
    except ValueError:
        return False
    return True


def conferir_host(host: str) -> str:
    limpo = host.lower().strip("[]").removesuffix(".")
    if e_ip(limpo):
        if not ip_publico(limpo):
            raise EnderecoRecusado("interno")
        return limpo
    if f".{limpo}".endswith(FINAIS_INTERNOS) or SEM_DOMINIO.fullmatch(limpo):
        raise EnderecoRecusado("interno")
    if not NOME.fullmatch(limpo):
        raise EnderecoRecusado("interno" if SO_NUMEROS.fullmatch(limpo) else "invalido")
    return limpo


def sem_pontos(caminho: str) -> str:
    saida: list[str] = []
    for segmento in caminho.split("/")[1:]:
        ponto = segmento.lower().replace("%2e", ".")
        if ponto == "..":
            saida = saida[:-1]
        elif ponto != ".":
            saida.append(segmento)
    if ponto in (".", ".."):
        saida.append("")
    return "/" + "/".join(saida)


def juntar(base: str, destino: str) -> str:
    origem, alvo = urlsplit(base), urlsplit(destino)
    relativo = alvo.path and not alvo.netloc and alvo.scheme in ("", origem.scheme)
    if not origem.netloc or not relativo:
        return urljoin(base, destino)
    pasta = "" if alvo.path.startswith("/") else origem.path.rpartition("/")[0] + "/"
    vazia = "?" if not alvo.query and destino.partition("#")[0].endswith("?") else ""
    caminho = sem_pontos(pasta + alvo.path) + vazia
    return alvo._replace(scheme=origem.scheme, netloc=origem.netloc, path=caminho).geturl()


def conferir_url(texto: str, base: httpx.URL | None = None) -> httpx.URL:
    try:
        url = httpx.URL(juntar(str(base), texto.strip()) if base else texto.strip())
        host = url.host
    except URL_INVALIDA:
        raise EnderecoRecusado("invalido") from None
    if not url.scheme or not host:
        raise EnderecoRecusado("invalido")
    if url.scheme not in ("http", "https"):
        raise EnderecoRecusado("esquema")
    if url.userinfo:
        raise EnderecoRecusado("usuario")
    if url.port is not None:
        raise EnderecoRecusado("porta")
    conferir_host(url.raw_host.decode("ascii", "replace"))
    return url.copy_with(fragment=None)
