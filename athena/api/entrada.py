import hashlib
import hmac
import logging
import re
from collections.abc import Collection
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

logger = logging.getLogger("athena.entrada")

TOLERANCIA_SEGUNDOS = 300
DE_OUTRO_TIPO = {"event", "message_type"}
INSTANTE = re.compile(r"[0-9]{1,12}")

Numero = Annotated[int, Field(strict=True, gt=0, lt=2**63)]


class DoChatwoot(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, extra="ignore", frozen=True)


class ComId(DoChatwoot):
    id: Numero


class ConversaRecebida(ComId):
    inbox_id: Numero


class Remetente(ComId):
    type: Literal["contact"] | None = None


class MensagemRecebida(ComId):
    event: Literal["message_created"]
    message_type: Literal["incoming"]
    private: StrictBool
    account: ComId
    inbox: ComId
    conversation: ConversaRecebida
    sender: Remetente


def instante_valido(instante: str, agora: float) -> bool:
    return bool(INSTANTE.fullmatch(instante)) and abs(agora - int(instante)) <= TOLERANCIA_SEGUNDOS


def assinatura_valida(segredo: str, assinatura: str, instante: str, corpo: bytes) -> bool:
    conta = hmac.new(segredo.encode(), f"{instante}.".encode() + corpo, hashlib.sha256)
    return hmac.compare_digest(f"sha256={conta.hexdigest()}".encode(), assinatura.encode())


def token_valido(esperado: str, cabecalho: str) -> bool:
    esquema, _, token = cabecalho.partition(" ")
    igual = hmac.compare_digest(esperado.encode(), token.strip().encode())
    return bool(esperado) and esquema.lower() == "bearer" and igual


def avisar_fora_do_formato(falha: ValidationError) -> None:
    lugares = [erro["loc"] for erro in falha.errors(include_input=False)]
    if not any(lugar and lugar[0] in DE_OUTRO_TIPO for lugar in lugares):
        campos = sorted({".".join(map(str, lugar)) or "corpo" for lugar in lugares})
        logger.warning("Entrega do Chatwoot fora do formato: %s", ", ".join(campos))


def aceitar(corpo: bytes, conta: int | None, caixas: Collection[int]) -> MensagemRecebida | None:
    try:
        mensagem = MensagemRecebida.model_validate_json(corpo)
    except ValidationError as falha:
        avisar_fora_do_formato(falha)
        return None
    caixa = mensagem.conversation.inbox_id
    publica_da_conta = not mensagem.private and mensagem.account.id == conta
    atendida = caixa == mensagem.inbox.id and caixa in caixas
    return mensagem if publica_da_conta and atendida else None
