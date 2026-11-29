from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from athena.sensor.faixas import Tipo, margem

FORA_DO_FORMATO = (AttributeError, KeyError, OverflowError, TypeError, ValueError)


@dataclass(frozen=True)
class PerguntaJev:
    tipo: Tipo
    instrucao: str
    criterios: dict[str, str] | list[str]

    @property
    def opcoes(self) -> set[str]:
        if isinstance(self.criterios, dict):
            return set(self.criterios)
        return {str(nivel) for nivel in range(len(self.criterios))}


@dataclass(frozen=True)
class Marca:
    pergunta: str
    tipo: Tipo
    resposta: str | None = None
    prob_sim: float | None = None
    confianca: float | None = None
    margem: float | None = None
    probabilidades: dict[str, float] | None = field(default=None, repr=False)
    descarte: str | None = None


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
    opcoes = pergunta.opcoes
    probabilidades = {str(k): float(v) for k, v in (resposta.get("probabilities") or {}).items()}
    confianca = float(resposta["confidence"])
    if not 0 <= confianca <= 1 or not all(0 <= p <= 1 for p in probabilidades.values()):
        raise ValueError
    lider = max(probabilidades, key=lambda opcao: probabilidades[opcao], default=None)
    escolha = resposta["choice"] if pergunta.tipo == "choice" else lider
    if escolha not in opcoes or not set(probabilidades) <= opcoes:
        raise ValueError
    if lider is not None and probabilidades.get(escolha) != probabilidades[lider]:
        raise ValueError
    return Marca(
        codigo,
        pergunta.tipo,
        escolha,
        None,
        confianca,
        margem(probabilidades),
        probabilidades or None,
    )


def marcar(codigo: str, pergunta: PerguntaJev, resposta: Any) -> Marca:
    if resposta is None:
        return Marca(codigo, pergunta.tipo, descarte="ausente")
    try:
        if resposta.get("type", pergunta.tipo) != pergunta.tipo:
            raise ValueError
        if pergunta.tipo == "noul":
            return marcar_noul(codigo, resposta)
        return marcar_opcao(codigo, pergunta, resposta)
    except FORA_DO_FORMATO as falha:
        return Marca(codigo, pergunta.tipo, descarte=type(falha).__name__)
