import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel

from athena.ia.openrouter import ErroFormato, custo_informado, enviar

CAMINHO = "/v1/chat/completions"
FORA_DO_FORMATO = (AttributeError, IndexError, KeyError, TypeError, ValueError)
CERCA = re.compile(r"^```(?:json)?\s*|\s*```$")


@dataclass(frozen=True)
class Uso:
    modelo: str | None
    custo_usd: float | None
    tokens_entrada: int | None
    tokens_saida: int | None


def numero(valor: Any) -> int | None:
    return None if valor is None else int(valor)


def ler_uso(dados: dict[str, Any]) -> Uso:
    uso = dados.get("usage") or {}
    return Uso(
        modelo=dados.get("model"),
        custo_usd=custo_informado(uso),
        tokens_entrada=numero(uso.get("prompt_tokens")),
        tokens_saida=numero(uso.get("completion_tokens")),
    )


def ler_resposta[T: BaseModel](dados: dict[str, Any], formato: type[T]) -> T:
    escolha = dados["choices"][0]
    if escolha.get("finish_reason") == "length":
        raise ValueError
    conteudo = escolha["message"]["content"] or ""
    return formato.model_validate_json(CERCA.sub("", conteudo.strip()))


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
    for modelo in modelos:
        custo = None
        try:
            dados = enviar(CAMINHO, corpo | {"model": modelo}, **opcoes)
            uso = ler_uso(dados)
            custo = uso.custo_usd
            saida = ler_resposta(dados, formato)
            return saida, replace(uso, custo_usd=somar(total, custo))
        except (ErroFormato, *FORA_DO_FORMATO):
            total = somar(total, custo)
    raise ErroFormato("nenhum modelo respondeu no formato pedido")


def somar(total: float | None, custo: float | None) -> float | None:
    return None if total is None or custo is None else total + custo
