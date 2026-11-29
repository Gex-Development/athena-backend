import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel

from athena.ia.openrouter import ErroFormato, ErroModelo, custo_informado, enviar

CAMINHO = "/v1/chat/completions"
FORA_DO_FORMATO = (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError)
CERCA = re.compile(r"^```(?:json)?\s*|\s*```$")


@dataclass(frozen=True)
class Uso:
    modelo: str | None
    custo_usd: float | None
    tokens_entrada: int | None
    tokens_saida: int | None


class ErroSemResposta(ErroFormato):
    def __init__(self, motivo: str, custo_usd: float | None) -> None:
        super().__init__(motivo)
        self.custo_usd = custo_usd


def contagem(valor: Any) -> int | None:
    return valor if type(valor) is int and valor >= 0 else None


def como_texto(valor: Any) -> str | None:
    return valor if isinstance(valor, str) else None


def ler_uso(dados: dict[str, Any]) -> Uso:
    uso = dados.get("usage")
    uso = uso if isinstance(uso, dict) else {}
    return Uso(
        modelo=como_texto(dados.get("model")),
        custo_usd=custo_informado(uso),
        tokens_entrada=contagem(uso.get("prompt_tokens")),
        tokens_saida=contagem(uso.get("completion_tokens")),
    )


def somar(total: float | None, custo: float | None) -> float | None:
    return None if total is None or custo is None else total + custo


def perguntar[T: BaseModel](
    sistema: str,
    usuario: str,
    formato: type[T],
    *,
    modelos: Sequence[str],
    max_tokens: int = 800,
    **opcoes: Any,
) -> tuple[T, Uso]:
    corpo = {
        "provider": {"require_parameters": True},
        "temperature": 0,
        "max_tokens": max_tokens,
        "usage": {"include": True},
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": formato.__name__.lower(),
                "strict": True,
                "schema": formato.model_json_schema(),
            },
        },
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": usuario},
        ],
    }
    total: float | None = 0.0
    for posicao, modelo in enumerate(modelos):
        try:
            dados = enviar(CAMINHO, corpo | {"model": modelo}, **opcoes)
        except ErroFormato:
            total = None
            continue
        except ErroModelo as falha:
            if posicao:
                falha.custo_usd = total
            raise
        uso = ler_uso(dados)
        total = somar(total, uso.custo_usd)
        try:
            escolha = dados["choices"][0]
            cortada = escolha.get("finish_reason") == "length"
            conteudo = CERCA.sub("", (escolha["message"]["content"] or "").strip())
            saida = None if cortada else formato.model_validate_json(conteudo)
        except FORA_DO_FORMATO:
            continue
        if saida is None:
            raise ErroSemResposta("a resposta do modelo foi cortada no limite de tamanho", total)
        return saida, replace(uso, custo_usd=total)
    raise ErroSemResposta("nenhum modelo respondeu no formato pedido", total)
