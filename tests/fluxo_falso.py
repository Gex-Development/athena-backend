from datetime import UTC, datetime, timedelta

from athena.agentes.modelos import Entrada
from athena.ferramentas.contratos import Canal, Fala, Mensagem

AGORA = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
TEXTO = "frase-inventada-do-cliente"


def fala(texto=TEXTO, minutos=0, autor="cliente"):
    return Fala(autor=autor, em_utc=AGORA - timedelta(minutes=minutos), texto=texto)


def mensagem(texto=TEXTO, minutos=0, conversa=77):
    quando = AGORA - timedelta(minutes=minutos)
    return Mensagem(conversa_id=conversa, contato_id=12, texto=texto, recebida_em=quando)


def entrada(**campos) -> Entrada:
    base = {
        "fila_id": 5,
        "tentativa": 1,
        "caixa_id": 62,
        "mensagem_id": 900,
        "mensagem": mensagem(),
        "canal": Canal.EMAIL,
        "falas": [fala()],
        "email": "ana@exemplo.com",
        "telefone": "+1 305 555 0199",
    }
    return Entrada(**base | campos)
