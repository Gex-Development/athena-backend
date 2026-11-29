import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

CodigoFalha = Literal[
    "nao_autorizado",
    "nao_encontrado",
    "limite",
    "indisponivel",
    "tempo",
    "resposta_invalida",
    "rota_recusada",
    "sem_configuracao",
]
POR_STATUS: Mapping[int, CodigoFalha] = {
    401: "nao_autorizado",
    403: "nao_autorizado",
    404: "nao_encontrado",
    408: "tempo",
    429: "limite",
}


class FalhaChatwoot(Exception):
    def __init__(self, codigo: CodigoFalha, status: int | None = None) -> None:
        super().__init__(f"Chatwoot: {codigo}" + (f" (HTTP {status})" if status else ""))
        self.codigo = codigo
        self.status = status


def falha_do_status(status: int) -> FalhaChatwoot | None:
    if 200 <= status < 300:
        return None
    if 500 <= status < 600:
        return FalhaChatwoot("indisponivel", status)
    return FalhaChatwoot(POR_STATUS.get(status, "resposta_invalida"), status)


class Prazo:
    def __init__(self, segundos: float = 20.0) -> None:
        if not math.isfinite(segundos):
            raise ValueError("o prazo precisa ser um número finito de segundos")
        self._fim = time.monotonic() + segundos

    def restante(self) -> float:
        return max(0.0, self._fim - time.monotonic())


@dataclass(frozen=True)
class Rota:
    metodo: Literal["GET", "POST"]
    modelo: str
    campos: frozenset[str] = frozenset()
    fixos: Mapping[str, object] = field(default_factory=dict)
    na_conta: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "fixos", MappingProxyType(dict(self.fixos)))
        if not all(isinstance(valor, str | int | None) for valor in self.fixos.values()):
            raise ValueError("valor fixo só pode ser texto, inteiro, booleano ou nulo")

    def atende(self, metodo: str, caminho: str) -> bool:
        partes = map(re.escape, re.split(r"\{[^{}/]+\}", self.modelo))
        padrao = "[1-9][0-9]{0,9}".join(partes)
        return metodo == self.metodo and re.fullmatch(padrao, caminho) is not None

    def aceita(self, corpo: Mapping[str, object] | None) -> bool:
        esperados = self.campos | self.fixos.keys()
        if not esperados or not isinstance(corpo, Mapping):
            return not esperados and corpo is None
        return set(corpo) == esperados and all(
            type(corpo[chave]) is type(valor) and corpo[chave] == valor
            for chave, valor in self.fixos.items()
        )


def achar_rota(
    rotas: tuple[Rota, ...], metodo: str, caminho: str, corpo: Mapping[str, object] | None
) -> Rota:
    for rota in rotas:
        if rota.atende(metodo, caminho) and rota.aceita(corpo):
            return rota
    raise FalhaChatwoot("rota_recusada")
