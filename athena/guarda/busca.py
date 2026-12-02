import asyncio
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Literal

import httpx
from dns import asyncresolver
from dns.exception import DNSException

from athena.guarda.enderecos import EnderecoRecusado, conferir_host, conferir_url, e_ip, ip_publico

Tipo = Literal["html", "texto", "pdf"]

PRAZO = 15.0
MB = 1024 * 1024
MAX_PDF = 25 * MB
MAX_TEXTO = 5 * MB
MAX_SALTOS = 5
REDIRECIONAM = (301, 302, 303, 307, 308)
TIPOS: dict[str, Tipo] = {
    "text/html": "html",
    "application/xhtml+xml": "html",
    "text/plain": "texto",
    "text/markdown": "texto",
    "application/pdf": "pdf",
    "application/x-pdf": "pdf",
}
SEM_TIPO = ("", "application/octet-stream", "binary/octet-stream")
FALHAS_DE_DNS = (DNSException, OSError, UnicodeError)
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
    "sem_destino": "A página redireciona sem dizer para onde.",
    "saltos": f"A página redireciona demais (mais de {MAX_SALTOS} saltos).",
    "tipo": "Tipo de conteúdo não suportado: a Athena lê páginas HTML, texto e PDF.",
}

Resolver = Callable[[str], Awaitable[list[str]]]
Transporte = httpx.AsyncBaseTransport | None


class BuscaFalhou(Exception):
    def __init__(self, codigo: str, mensagem: str | None = None) -> None:
        super().__init__(mensagem or MENSAGENS[codigo])
        self.codigo = codigo


@dataclass(frozen=True)
class Baixado:
    url: str = field(repr=False)
    tipo: Tipo
    corpo: bytes = field(repr=False)
    tipo_informado: str = field(default="", repr=False)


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


def conferir_status(status: int) -> None:
    if status in (404, 410):
        raise BuscaFalhou("nao_existe", f"A página não existe mais (erro {status}).")
    if status in (401, 403):
        raise BuscaFalhou(
            "sem_acesso",
            f"O site recusou o acesso (erro {status}): a página pede login ou bloqueia leitores "
            "automáticos.",
        )
    if not 200 <= status < 300:
        raise BuscaFalhou("status", f"O site respondeu com erro {status}.")


async def ler_documento(resposta: httpx.Response) -> tuple[Tipo, bytes]:
    mime = resposta.headers.get("content-type", "").split(";")[0].strip().lower()
    tipo = TIPOS.get(mime)
    if not tipo and mime not in SEM_TIPO:
        raise BuscaFalhou("tipo")
    if resposta.headers.get("content-encoding", "").strip().lower() not in ("", "identity"):
        raise BuscaFalhou("compressao")
    teto = MAX_TEXTO if tipo in ("html", "texto") else MAX_PDF
    corpo = bytearray()
    async for pedaco in resposta.aiter_raw():
        corpo += pedaco
        if len(corpo) > teto:
            raise BuscaFalhou(
                "grande", f"O arquivo passa do limite de {teto // MB} MB e não foi aberto."
            )
    if not tipo and b"%PDF-" not in corpo[:1024]:
        raise BuscaFalhou("tipo")
    return tipo or "pdf", bytes(corpo)


async def pedir(url: httpx.URL, resolver: Resolver, transporte: Transporte) -> Baixado | httpx.URL:
    host = conferir_host(url.raw_host.decode("ascii"))
    ip = await ip_conferido(host, resolver)
    proprio = nullcontext(transporte) if transporte else httpx.AsyncHTTPTransport(trust_env=False)
    async with proprio as rede:
        resposta = await rede.handle_async_request(montar_pedido(url, host, ip))
        try:
            if {"transfer-encoding", "content-length"} <= resposta.headers.keys():
                raise BuscaFalhou("inacessivel")
            if resposta.status_code in REDIRECIONAM:
                destino = resposta.headers.get("location", "").partition("#")[0].strip()
                if not destino:
                    raise BuscaFalhou("sem_destino")
                return conferir_url(destino, url)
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
    except FALHAS_DE_HTTP:
        raise BuscaFalhou("inacessivel") from None
