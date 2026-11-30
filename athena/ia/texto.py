from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from athena.ia.estruturado import (
    CAMINHO,
    FORA_DO_FORMATO,
    ErroSemResposta,
    Uso,
    como_texto,
    ler_uso,
)
from athena.ia.openrouter import enviar


@dataclass(frozen=True)
class TextoDoModelo:
    conteudo: str = field(repr=False)
    motivo_parada: str | None
    uso: Uso


def completar(
    mensagens: Sequence[Mapping[str, str]],
    *,
    modelo: str,
    max_tokens: int,
    temperatura: float,
    esforco: str | None,
    **opcoes: Any,
) -> TextoDoModelo:
    corpo = {
        "model": modelo,
        "messages": [dict(mensagem) for mensagem in mensagens],
        "temperature": temperatura,
        "max_tokens": max_tokens,
        "reasoning": {"effort": esforco} if esforco else {"enabled": False},
        "usage": {"include": True},
        "stream": False,
    }
    dados = enviar(CAMINHO, corpo, **opcoes)
    uso = ler_uso(dados)
    try:
        escolha = dados["choices"][0]
        conteudo = escolha["message"]["content"]
        conteudo = "" if conteudo is None else conteudo.strip()
        return TextoDoModelo(conteudo, como_texto(escolha.get("finish_reason")), uso)
    except FORA_DO_FORMATO:
        raise ErroSemResposta("o modelo respondeu fora do formato pedido", uso.custo_usd) from None
