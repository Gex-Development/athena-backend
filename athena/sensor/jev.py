from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from athena.ia.openrouter import ErroFormato, custo_informado, enviar
from athena.sensor.marcas import FORA_DO_FORMATO, Marca, PerguntaJev, marcar

CAMINHO = "/alpha/decisions"
MODELO = "typesafe/jev-1.13"


@dataclass(frozen=True)
class Leitura:
    marcas: dict[str, Marca]
    modelo: str | None
    id: str | None
    custo_usd: float | None
    tokens_entrada: int | None
    ausentes: list[str]
    invalidas: list[str]


def ler(dados: dict[str, Any], perguntas: Mapping[str, PerguntaJev]) -> Leitura:
    respostas = dados.get("answers") or {}
    marcas = {codigo: marcar(codigo, p, respostas.get(codigo)) for codigo, p in perguntas.items()}
    ausentes = [c for c, marca in marcas.items() if marca.descarte == "ausente"]
    invalidas = [c for c, marca in marcas.items() if marca.descarte not in (None, "ausente")]
    if invalidas and len(invalidas) + len(ausentes) == len(marcas):
        raise ErroFormato("nenhuma resposta do Jev no formato pedido")
    uso = dados.get("usage") or {}
    tokens = uso.get("input_tokens")
    return Leitura(
        marcas=marcas,
        modelo=dados.get("model"),
        id=dados.get("id"),
        custo_usd=custo_informado(uso),
        tokens_entrada=None if tokens is None else int(tokens),
        ausentes=ausentes,
        invalidas=invalidas,
    )


def decidir(
    estado: dict[str, Any] | str,
    perguntas: Mapping[str, PerguntaJev],
    *,
    sessao: str | None = None,
    **opcoes: Any,
) -> Leitura:
    corpo: dict[str, Any] = {
        "model": MODELO,
        "state": estado,
        "questions": {
            codigo: {"type": p.tipo, "instructions": p.instrucao, "criteria": p.criterios}
            for codigo, p in perguntas.items()
        },
    }
    if sessao:
        corpo["session_id"] = sessao[:256]
    dados = enviar(CAMINHO, corpo, **opcoes)
    try:
        return ler(dados, perguntas)
    except FORA_DO_FORMATO as falha:
        tipo = type(falha).__name__
        raise ErroFormato(f"resposta do Jev em formato inesperado: {tipo}") from None
