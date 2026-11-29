from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from athena.ferramentas.contratos import Confianca

Tipo = Literal["noul", "choice", "score"]
Corte = Annotated[float, Field(gt=0, lt=1)]


class Cortes(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alto: Corte
    baixo: Corte

    @model_validator(mode="after")
    def em_ordem(self) -> Self:
        if self.baixo >= self.alto:
            raise ValueError("o corte baixo precisa ser menor que o alto")
        return self


def confianca(tipo: Tipo, resposta: float) -> float:
    if not 0 <= resposta <= 1:
        raise ValueError("probabilidade ou confiança fora de 0 a 1")
    if tipo == "noul":
        return max(resposta, 1 - resposta)
    if tipo in ("choice", "score"):
        return resposta
    raise ValueError(f"tipo de pergunta desconhecido: {tipo}")


def faixa(tipo: Tipo, resposta: float | None, cortes: Cortes) -> Confianca:
    if resposta is None:
        return Confianca.INDEFINIDO
    valor = confianca(tipo, resposta)
    if valor >= cortes.alto:
        return Confianca.ALTA
    if valor < cortes.baixo:
        return Confianca.INDEFINIDO
    return Confianca.A_CONFIRMAR


def margem(probabilidades: Mapping[str, float] | None) -> float | None:
    if not probabilidades:
        return None
    maiores = [*sorted(probabilidades.values(), reverse=True), 0.0]
    return round(maiores[0] - maiores[1], 5)
