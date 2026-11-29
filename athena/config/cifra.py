import base64
import os
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, Field

TAMANHO_DA_CHAVE = 32
TAMANHO_DO_NONCE = 12
ILEGIVEL = (InvalidTag, ValueError)


class SegredoIlegivel(Exception):
    pass


class ChaveInvalida(SegredoIlegivel):
    pass


class SegredoCifrado(BaseModel, hide_input_in_errors=True):
    versao: Literal[1] = 1
    nonce: str = Field(repr=False)
    dados: str = Field(repr=False)


def abrir_cofre(chave: str | None) -> AESGCM:
    try:
        aberta = base64.b64decode(chave or "", validate=True)
    except ValueError:
        aberta = b""
    if len(aberta) != TAMANHO_DA_CHAVE:
        raise ChaveInvalida("ATHENA_INTEGRATIONS_KEY ausente ou inválida")
    return AESGCM(aberta)


def cifrar(chave: str | None, contexto: str, texto: str) -> SegredoCifrado:
    cofre = abrir_cofre(chave)
    nonce = os.urandom(TAMANHO_DO_NONCE)
    try:
        claro = texto.encode()
    except UnicodeEncodeError:
        raise ValueError("o segredo não é um texto válido") from None
    dados = cofre.encrypt(nonce, claro, contexto.encode())
    return SegredoCifrado(
        nonce=base64.b64encode(nonce).decode(), dados=base64.b64encode(dados).decode()
    )


def decifrar(chave: str | None, contexto: str, segredo: SegredoCifrado) -> str:
    cofre = abrir_cofre(chave)
    try:
        nonce = base64.b64decode(segredo.nonce, validate=True)
        dados = base64.b64decode(segredo.dados, validate=True)
        return cofre.decrypt(nonce, dados, contexto.encode()).decode()
    except ILEGIVEL:
        raise SegredoIlegivel("segredo ilegível com a chave atual") from None
