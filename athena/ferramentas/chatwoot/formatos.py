import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from athena.ferramentas.chatwoot.modelos import Contato, Conversa

BRASILIA = ZoneInfo("America/Sao_Paulo")
HORARIOS = "Horários de Brasília"
STATUS = {"open": "aberta", "resolved": "resolvida", "pending": "pendente", "snoozed": "adiada"}
CANAIS = {
    "Channel::Whatsapp": "WhatsApp",
    "Channel::WebWidget": "Chat do site",
    "Channel::Api": "API",
    "Channel::Email": "E-mail",
    "Channel::FacebookPage": "Facebook",
    "Channel::TwilioSms": "Twilio (SMS/WhatsApp)",
    "Channel::Sms": "SMS",
    "Channel::Line": "LINE",
    "Channel::TwitterProfile": "X (Twitter)",
}


def digitos(texto: str | None) -> str:
    return re.sub(r"[^0-9]", "", texto or "")


def _chave_brasileira(numero: str) -> str | None:
    if len(numero) in (12, 13) and numero.startswith("55"):
        numero = numero[2:]
    if len(numero) == 11 and numero[2] == "9":
        return numero[:2] + numero[3:]
    return numero if len(numero) == 10 else None


def telefone_confere(informado: str, gravado: str | None) -> bool:
    a, b = digitos(informado), digitos(gravado)
    menor = min(len(a), len(b))
    if menor < 8 or a[-8:] != b[-8:]:
        return False
    if menor <= 9:
        return True
    chave_a, chave_b = _chave_brasileira(a), _chave_brasileira(b)
    if chave_a and chave_b:
        return chave_a == chave_b
    finais = min(menor, 11)
    return a[-finais:] == b[-finais:]


def data_br(momento: datetime | None) -> str | None:
    return momento.astimezone(BRASILIA).strftime("%d/%m/%Y %H:%M") if momento else None


def compacto(campos: Mapping[str, Any]) -> dict[str, Any]:
    vazios = (None, "", [], {})
    return {k: v for k, v in campos.items() if v not in vazios and v is not False}


def contato_saida(contato: Contato | None) -> dict[str, Any]:
    if contato is None:
        return {}
    return compacto({"nome": contato.nome, "email": contato.email, "telefone": contato.telefone})


def conversa_saida(conversa: Conversa, caixa: str | None, com_contato: bool) -> dict[str, Any]:
    canal = conversa.canal or ""
    return compacto(
        {
            "conversa": conversa.numero,
            "conta": conversa.conta,
            "status": STATUS.get(conversa.status or "", conversa.status),
            "caixa": caixa,
            "canal": CANAIS.get(canal, canal.removeprefix("Channel::")),
            "contato": contato_saida(conversa.contato) if com_contato else None,
            "criada_em": data_br(conversa.criada_em),
            "ultima_atividade": data_br(conversa.ultima_atividade),
        }
    )
