import asyncio
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import httpx

from athena.guarda.enderecos import EnderecoRecusado, conferir_host, conferir_url, e_ip, ip_publico

PRAZO = 15.0
MAX_CORPO = 25 * 1024 * 1024
FILA_DE_DNS = ThreadPoolExecutor(max_workers=32, thread_name_prefix="dns")
FALHAS_DE_DNS = (OSError, UnicodeError)
FALHAS_DE_HTTP = (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, OSError)
CABECALHOS = {
    "User-Agent": "Mozilla/5.0 (compatible; Athena-GEX/1.0; copiloto interno de suporte)",
    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.8,*/*;q=0.5",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
    "Connection": "close",
}
MENSAGENS = {
    "dns": "Não encontrei esse endereço (o nome do site não existe ou o DNS não respondeu).",
    "prazo": "O site demorou demais para responder.",
    "inacessivel": "Não consegui falar com o site (conexão recusada, interrompida ou insegura).",
    "compressao": "A página veio numa compressão que a Athena não lê.",
    "grande": "O arquivo passa do limite de 25 MB e não foi aberto.",
}

Resolver = Callable[[str], list[str]]
Transporte = httpx.AsyncBaseTransport | None


class BuscaFalhou(Exception):
    def __init__(self, codigo: str, mensagem: str | None = None) -> None:
        super().__init__(mensagem or MENSAGENS[codigo])
        self.codigo = codigo


@dataclass(frozen=True)
class Baixado:
    url: str = field(repr=False)
    corpo: bytes = field(repr=False)


def resolver_no_dns(host: str) -> list[str]:
    return [str(achado[4][0]) for achado in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]


async def ip_conferido(host: str, resolver: Resolver) -> str:
    if e_ip(host):
        return host
    try:
        ips = await asyncio.get_running_loop().run_in_executor(FILA_DE_DNS, resolver, host)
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


async def ler_corpo(resposta: httpx.Response) -> bytes:
    if resposta.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
        raise BuscaFalhou("compressao")
    corpo = bytearray()
    async for pedaco in resposta.aiter_raw():
        corpo += pedaco
        if len(corpo) > MAX_CORPO:
            raise BuscaFalhou("grande")
    return bytes(corpo)


async def pedir(url: httpx.URL, resolver: Resolver, transporte: Transporte) -> Baixado:
    host = conferir_host(url.raw_host.decode("ascii"))
    ip = await ip_conferido(host, resolver)
    async with transporte or httpx.AsyncHTTPTransport(trust_env=False) as rede:
        resposta = await rede.handle_async_request(montar_pedido(url, host, ip))
        try:
            if not resposta.is_success:
                raise BuscaFalhou("status", f"O site respondeu com HTTP {resposta.status_code}.")
            return Baixado(str(url), await ler_corpo(resposta))
        finally:
            await resposta.aclose()


def buscar_publico(
    texto: str,
    *,
    resolver: Resolver = resolver_no_dns,
    transporte: Transporte = None,
    prazo: float = PRAZO,
) -> Baixado:
    url = conferir_url(texto)
    try:
        return asyncio.run(asyncio.wait_for(pedir(url, resolver, transporte), prazo))
    except TimeoutError:
        raise BuscaFalhou("prazo") from None
    except FALHAS_DE_HTTP:
        raise BuscaFalhou("inacessivel") from None
