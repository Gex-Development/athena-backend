import asyncio
import ssl
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx
from dns import asyncresolver
from dns.exception import DNSException

from athena.guarda.download import Tipo, ler_documento
from athena.guarda.enderecos import EnderecoRecusado, conferir_host, conferir_url, e_ip, ip_publico
from athena.guarda.falhas import MAX_SALTOS, BuscaFalhou

PRAZO = 15.0
REDIRECIONAM = (301, 302, 303, 307, 308)
NAO_EXISTE = (404, 410)
SEM_ACESSO = (401, 403)
FALHAS_DE_DNS = (DNSException, OSError, UnicodeError)
FALHAS_DE_HTTP = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError)
CABECALHOS = {
    "User-Agent": "Mozilla/5.0 (compatible; Athena-GEX/1.0; copiloto interno de suporte)",
    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.8,*/*;q=0.5",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
    "Connection": "close",
}

Resolver = Callable[[str], Awaitable[list[str]]]
Transporte = httpx.AsyncBaseTransport | None


@dataclass(frozen=True)
class Baixado:
    url: str = field(repr=False)
    tipo: Tipo
    corpo: bytes = field(repr=False)
    tipo_informado: str = field(repr=False)


async def resolver_no_dns(host: str) -> list[str]:
    return list((await asyncresolver.resolve_name(host, lifetime=PRAZO)).addresses())


async def ip_conferido(host: str, resolver: Resolver) -> str:
    if e_ip(host):
        return host
    try:
        ips = await resolver(host)
    except FALHAS_DE_DNS:
        raise BuscaFalhou("dns") from None
    if not ips:
        raise BuscaFalhou("dns")
    if not all(ip_publico(ip) for ip in ips):
        raise EnderecoRecusado("interno")
    return next((ip for ip in ips if ":" not in ip), ips[0])


def montar_pedido(url: httpx.URL, host: str, ip: str) -> httpx.Request:
    extensoes = {} if e_ip(host) else {"sni_hostname": host}
    cabecalhos = {**CABECALHOS, "Host": url.netloc.decode("ascii")}
    return httpx.Request("GET", url.copy_with(host=ip), headers=cabecalhos, extensions=extensoes)


def destino_do_salto(resposta: httpx.Response, url: httpx.URL) -> httpx.URL:
    destinos = {destino.strip() for destino in resposta.headers.get_list("location")}
    if len(destinos) != 1 or "" in destinos:
        raise BuscaFalhou("sem_destino")
    return conferir_url(destinos.pop(), url)


def conferir_status(status: int) -> None:
    if status in NAO_EXISTE:
        raise BuscaFalhou("nao_existe", f"A página não existe (HTTP {status}).")
    if status in SEM_ACESSO:
        raise BuscaFalhou(
            "sem_acesso",
            f"O site recusou o acesso (HTTP {status}): a página pede login ou bloqueia "
            "leitores automáticos.",
        )
    if not 200 <= status < 300:
        raise BuscaFalhou("status", f"O site respondeu com HTTP {status}.")


async def pedir(url: httpx.URL, resolver: Resolver, transporte: Transporte) -> Baixado | httpx.URL:
    host = conferir_host(url.raw_host.decode("ascii"))
    ip = await ip_conferido(host, resolver)
    async with transporte or httpx.AsyncHTTPTransport(trust_env=False) as rede:
        resposta = await rede.handle_async_request(montar_pedido(url, host, ip))
        try:
            if resposta.status_code in REDIRECIONAM:
                return destino_do_salto(resposta, url)
            conferir_status(resposta.status_code)
            tipo, corpo = await ler_documento(resposta)
            return Baixado(str(url), tipo, corpo, resposta.headers.get("content-type", ""))
        finally:
            await resposta.aclose()


async def seguir(url: httpx.URL, resolver: Resolver, transporte: Transporte) -> Baixado:
    for _ in range(MAX_SALTOS + 1):
        achado = await pedir(url, resolver, transporte)
        if isinstance(achado, Baixado):
            return achado
        url = achado
    raise BuscaFalhou("saltos")


def codigo_da_rede(falha: BaseException | None) -> str:
    while falha:
        if isinstance(falha, ssl.SSLCertVerificationError):
            return "certificado"
        falha = falha.__cause__ or falha.__context__
    return "inacessivel"


def buscar_publico(
    texto: str,
    *,
    resolver: Resolver = resolver_no_dns,
    transporte: Transporte = None,
    prazo: float = PRAZO,
) -> Baixado:
    url = conferir_url(texto)
    try:
        return asyncio.run(asyncio.wait_for(seguir(url, resolver, transporte), prazo))
    except TimeoutError:
        raise BuscaFalhou("prazo") from None
    except FALHAS_DE_HTTP as falha:
        raise BuscaFalhou(codigo_da_rede(falha)) from None
