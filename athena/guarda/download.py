import re
from typing import Literal

import httpx

from athena.guarda.falhas import BuscaFalhou

Tipo = Literal["html", "texto", "pdf"]

MB = 1024 * 1024
MAX_PDF = 25 * MB
MAX_TEXTO = 5 * MB
TIPOS: dict[str, Tipo] = {
    "text/html": "html",
    "application/xhtml+xml": "html",
    "text/plain": "texto",
    "text/markdown": "texto",
    "application/pdf": "pdf",
    "application/x-pdf": "pdf",
}
SEM_TIPO = ("", "application/octet-stream", "binary/octet-stream")
INICIO_DO_PDF = 1024
TAMANHO = re.compile(r"[0-9]{1,18}")


def tipo_declarado(cabecalhos: httpx.Headers) -> Tipo | None:
    declarados = cabecalhos.get_list("content-type") or [""]
    mimes = {declarado.split(";")[0].strip().lower() for declarado in declarados}
    mime = mimes.pop()
    if mimes or "," in "".join(declarados) or mime not in (*TIPOS, *SEM_TIPO):
        raise BuscaFalhou("tipo")
    return TIPOS.get(mime)


def conferir_compressao(cabecalhos: httpx.Headers) -> None:
    if cabecalhos.get("content-encoding", "").strip().lower() not in ("", "identity"):
        raise BuscaFalhou("compressao")


def conferir_tamanho(tamanho: int, teto: int) -> None:
    if tamanho > teto:
        raise BuscaFalhou(
            "grande", f"O conteúdo passa do limite de {teto // MB} MB e não foi aberto."
        )


def conferir_pdf(corpo: bytes | bytearray) -> None:
    if b"%PDF-" not in corpo[:INICIO_DO_PDF]:
        raise BuscaFalhou("tipo")


async def ler_documento(resposta: httpx.Response) -> tuple[Tipo, bytes]:
    tipo = tipo_declarado(resposta.headers)
    conferir_compressao(resposta.headers)
    teto = MAX_TEXTO if tipo in ("html", "texto") else MAX_PDF
    declarado = resposta.headers.get("content-length", "")
    if TAMANHO.fullmatch(declarado):
        conferir_tamanho(int(declarado), teto)
    corpo = bytearray()
    async for pedaco in resposta.aiter_raw():
        corpo += pedaco
        conferir_tamanho(len(corpo), teto)
        if not tipo and len(corpo) >= INICIO_DO_PDF:
            conferir_pdf(corpo)
    if not tipo:
        conferir_pdf(corpo)
    return tipo or "pdf", bytes(corpo)
