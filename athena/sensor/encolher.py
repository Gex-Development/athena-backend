from collections.abc import Mapping
from typing import Any

from athena.ia.openrouter import ErroEstadoGrande
from athena.sensor.jev import Leitura, decidir
from athena.sensor.marcas import PerguntaJev

NIVEIS = ((40, 2000), (20, 1000), (10, 600))


def cortar_lista(itens: list[Any], limite: int) -> list[Any]:
    if len(itens) <= limite:
        return itens
    return [{"omitted": len(itens) - limite}, *itens[-limite:]]


def encolher(estado: dict[str, Any], mensagens: int, caracteres: int) -> dict[str, Any]:
    conversa = estado["conversation"]
    if len(conversa) > mensagens:
        meio = (mensagens - 1) // 2
        aviso = {
            "i": conversa[meio]["i"],
            "from": "agent",
            "t": conversa[meio]["t"],
            "text": f"[{len(conversa) - 2 * meio} messages omitted from the middle of this case]",
        }
        conversa = [*conversa[:meio], aviso, *conversa[-meio:]]
    resumo = {
        campo: cortar_lista(valor, mensagens) if isinstance(valor, list) else valor
        for campo, valor in estado["order_summary"].items()
    }
    curta = [m if m.get("target") else {**m, "text": m["text"][:caracteres]} for m in conversa]
    return {**estado, "conversation": curta, "order_summary": resumo}


def decidir_com_corte(
    estado: dict[str, Any], perguntas: Mapping[str, PerguntaJev], **opcoes: Any
) -> Leitura:
    try:
        return decidir(estado, perguntas, **opcoes)
    except ErroEstadoGrande as falha:
        ultima, anterior = falha, estado
    for mensagens, caracteres in NIVEIS:
        menor = encolher(estado, mensagens, caracteres)
        if menor == anterior:
            continue
        try:
            return decidir(menor, perguntas, **opcoes)
        except ErroEstadoGrande as falha:
            ultima, anterior = falha, menor
    raise ultima
