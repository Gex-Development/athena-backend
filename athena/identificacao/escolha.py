from collections.abc import Sequence
from typing import Literal

from athena.identificacao.extracao import unicos
from athena.identificacao.identificar import SEPARADORES
from athena.identificacao.janela import normalizar_codigo
from athena.identificacao.pedidos import Grupo, Indice
from athena.sensor.estado import Msg, limpar

ADICIONAIS = ("up", "down", "dw")


def codigos_do_tipo(grupo: Grupo, *tipos: str) -> set[str]:
    return {
        normalizar_codigo(item.codigo)
        for item in grupo.itens
        if item.codigo and (item.tipo or "").strip().lower().startswith(tipos)
    }


def citados_por(
    autor: Literal["cliente", "agente"], mensagens: Sequence[Msg], grupo: Grupo
) -> list[str]:
    textos = (limpar(m.texto) for m in mensagens if m.autor == autor)
    return Indice().citados_no_texto(textos, [grupo])


def citados_no_campo(campo: str | None, grupo: Grupo) -> list[str]:
    partes = map(normalizar_codigo, SEPARADORES.split(campo or ""))
    return [codigo for codigo in unicos(partes) if codigo in grupo.citaveis]


def escolher_codigo(grupo: Grupo, campo: str | None, mensagens: Sequence[Msg]) -> tuple[str, bool]:
    codigos = unicos(map(normalizar_codigo, grupo.codigos)) or [normalizar_codigo(grupo.id_grupo)]
    if len(codigos) == 1:
        return codigos[0], not codigos[0]
    confiaveis = citados_por("cliente", mensagens, grupo) or citados_no_campo(campo, grupo)
    if achados := confiaveis or citados_por("agente", mensagens, grupo):
        do_grupo = [codigo for codigo in codigos if codigo in achados]
        certo = len(confiaveis) == len(do_grupo) == 1
        return (do_grupo or codigos)[0], not certo
    extras = codigos_do_tipo(grupo, *ADICIONAIS) - codigos_do_tipo(grupo, "front")
    adicionais = [codigo for codigo in codigos if codigo in extras]
    return (adicionais or codigos)[0], len(adicionais) != 1
