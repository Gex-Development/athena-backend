from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from athena.sensor.faixas import Tipo, margem


@dataclass(frozen=True)
class PerguntaJev:
    tipo: Tipo
    instrucao: str
    criterios: dict[str, str] | list[str]


@dataclass(frozen=True)
class Marca:
    pergunta: str
    tipo: Tipo
    resposta: str | None = None
    prob_sim: float | None = None
    confianca: float | None = None
    margem: float | None = None
    probabilidades: dict[str, float] | None = field(default=None, repr=False)


def marcar_noul(codigo: str, resposta: Mapping[str, Any]) -> Marca:
    sim = float(resposta["noul"])
    if not 0 <= sim <= 1:
        raise ValueError
    return Marca(
        codigo,
        "noul",
        "sim" if sim >= 0.5 else "nao",
        sim,
        max(sim, 1 - sim),
        round(abs(2 * sim - 1), 5),
        {"sim": sim, "nao": round(1 - sim, 5)},
    )


def marcar_opcao(codigo: str, pergunta: PerguntaJev, resposta: Mapping[str, Any]) -> Marca:
    probabilidades = {str(k): float(v) for k, v in (resposta.get("probabilities") or {}).items()}
    confianca = float(resposta["confidence"])
    if pergunta.tipo == "choice":
        escolha = resposta["choice"]
        conhecidas = set(pergunta.criterios)
    else:
        escolha = max(probabilidades, key=lambda nivel: probabilidades[nivel])
        conhecidas = set(probabilidades)
    if escolha not in conhecidas or not 0 <= confianca <= 1:
        raise ValueError
    return Marca(
        codigo,
        pergunta.tipo,
        str(escolha),
        None,
        confianca,
        margem(probabilidades),
        probabilidades or None,
    )


def marcar(codigo: str, pergunta: PerguntaJev, resposta: Any) -> Marca:
    try:
        if resposta.get("type", pergunta.tipo) != pergunta.tipo:
            raise ValueError
        if pergunta.tipo == "noul":
            return marcar_noul(codigo, resposta)
        return marcar_opcao(codigo, pergunta, resposta)
    except AttributeError, KeyError, TypeError, ValueError:
        return Marca(codigo, pergunta.tipo)
