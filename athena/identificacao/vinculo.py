import time
from collections.abc import Sequence
from datetime import UTC
from typing import Any

from athena.ia.estruturado import ErroSemResposta
from athena.identificacao.identificar import Vinculo
from athena.identificacao.pedidos import Grupo, Item
from athena.sensor.consulta import ORCAMENTO, Sensor
from athena.sensor.estado import Msg, montar
from athena.sensor.marcas import PerguntaJev

CODIGO = "vinculo_pedido"
PERGUNTA = PerguntaJev(
    "noul",
    "Read the whole conversation. The order in `order_summary` is one of the customer's recent "
    "orders. Is this conversation about this order (product, date, value)?",
    {
        "true": "The customer talks about this order: same product, or a date/value that fits it, "
        "or asks to cancel/refund everything they bought.",
        "false": "The conversation is about another product or order, or nothing links it to this "
        "order.",
    },
)


def descrever(item: Item) -> str:
    nome = ": ".join(parte for parte in (item.tipo, item.produto) if parte)
    return f"{nome} (US$ {item.cobrado_usd:.2f})".strip()


def resumo_do_pedido(grupo: Grupo) -> dict[str, Any]:
    itens = sorted(grupo.itens, key=lambda item: item.comprado_em)
    return {
        "identified": True,
        "product": grupo.produto,
        "purchase_date": grupo.comprado_em.astimezone(UTC).date().isoformat(),
        "value_usd": float(round(sum(i.cobrado_usd for i in itens), 2)) if itens else None,
        "items": len(itens) or None,
        "line_items": [descrever(item) for item in itens] or None,
        "platform": grupo.gateway,
    }


def perguntar_vinculo(
    sensor: Sensor,
    conversa_id: int,
    mensagens: Sequence[Msg],
    canal: str,
    produto: str | None,
    grupo: Grupo,
) -> Vinculo:
    estado = montar(mensagens, None, canal, produto, resumo_do_pedido(grupo))
    prazo = time.monotonic() + ORCAMENTO
    marca, custo = sensor.ler(CODIGO, PERGUNTA, estado, f"conv-{conversa_id}", prazo)
    if marca.prob_sim is None:
        raise ErroSemResposta("o Jev não respondeu se a conversa é sobre a compra", custo)
    return Vinculo(marca.prob_sim, custo)
