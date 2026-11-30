import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from typing import Literal, Protocol

from pydantic import AwareDatetime, Field

from athena.identificacao.pedidos import DoLake

Autor = Literal["gex", "logicall", "buygoods", "self_service", "disputa", "sem_informacao"]

FORA_DO_ATENDIMENTO: frozenset[Autor] = frozenset({"buygoods", "self_service", "disputa"})
ACAO = re.compile(
    r"canceled by|refunded by|partial refund|save the sale|chargeback|merchantdispute|blacklisting",
    re.IGNORECASE,
)
EXECUTOR = re.compile(r"(?:canceled|refunded) by ([^(]*)", re.IGNORECASE)
PELO_TEXTO: tuple[tuple[Autor, str], ...] = (
    ("buygoods", r"save the sale"),
    ("disputa", r"chargeback|merchantdispute|\bRDR\b|\(VE\)|\(ET\)|\bCBNA\b|\(CBN\)|CB911"),
    ("sem_informacao", r"testorder"),
    ("self_service", r"self-service lookup"),
    ("buygoods", r"customer (?:victoria|katie)|agent (?:victoria|lookup)"),
    ("buygoods", r"product returned|blacklisting"),
)
CONTAS_LOGICALL = {"logicall", "martin"}
EX_AGENTES = frozenset(
    {
        "0950d138b2d57988c1e0c7fd5c78abbf680624f6ee68301699e8c60c31f3812f",
        "5fc049fd5139c8df1bbbd1bb6fb19d0e723d19b80622a8d228faf8ef4bf13780",
        "cde974ea29f7a8bf1e3cd77e268b090d035f08e2dc406bcf302ef08a7d510d8f",
        "dd0bc9a94ce4a56c47a352e4d4ca777aceef995dd31631ab4e6aab3ba112f810",
    }
)
TIME_DO_AGENTE = re.compile(r"\s*-\s*[A-Za-z0-9]{2,4}\s*$")
SUFIXO_DO_PEDIDO = re.compile(r"-[A-Z][0-9]+$")


def simples(nome: str | None) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome or "").encode("ascii", "ignore").decode()
    return " ".join(sem_acento.split()).lower()


def nomes_dos_agentes(nomes: Iterable[str]) -> frozenset[str]:
    return frozenset(simples(TIME_DO_AGENTE.sub("", nome)) for nome in nomes) - {""}


class Nota(DoLake):
    codigo: str = Field(repr=False)
    criada_em: AwareDatetime | None
    texto: str | None = Field(default=None, repr=False, exclude=True)
    assinante: str | None = Field(default=None, repr=False, exclude=True)


@dataclass(frozen=True)
class NotaClassificada:
    codigo: str = field(repr=False)
    criada_em: datetime | None
    autor: Autor


class FonteNotas(Protocol):
    def buscar(self, codigos: frozenset[str]) -> Sequence[Nota]: ...


def autor_da_nota(texto: str, assinante: str | None, agentes: Collection[str]) -> Autor:
    for autor, padrao in PELO_TEXTO:
        if re.search(padrao, texto, re.IGNORECASE):
            return autor
    achado = EXECUTOR.search(texto)
    executor = simples(achado[1] if achado else None)
    if {simples(assinante), executor} & CONTAS_LOGICALL:
        return "logicall"
    ex_agente = sha256(executor.encode()).hexdigest() in EX_AGENTES
    return "gex" if executor and (executor in agentes or ex_agente) else "buygoods"


def classificar_notas(
    notas: Iterable[Nota], agentes: Collection[str]
) -> tuple[NotaClassificada, ...]:
    return tuple(
        NotaClassificada(
            nota.codigo, nota.criada_em, autor_da_nota(nota.texto, nota.assinante, agentes)
        )
        for nota in notas
        if nota.texto and ACAO.search(nota.texto)
    )


def autor_pela_nota(
    codigo: str | None, feito_em: datetime | None, notas: Sequence[NotaClassificada]
) -> Autor | None:
    pedido = (codigo or "").strip().upper()
    base = SUFIXO_DO_PEDIDO.sub("", pedido)
    codigos = [(nota.codigo.strip().upper(), nota) for nota in notas]
    candidatas = [nota for da_nota, nota in codigos if da_nota == pedido] or [
        nota for da_nota, nota in codigos if SUFIXO_DO_PEDIDO.sub("", da_nota) == base
    ]
    if not (base and candidatas):
        return None

    def distancia(nota: NotaClassificada) -> float:
        if feito_em is None or nota.criada_em is None:
            return float("inf")
        return abs((nota.criada_em - feito_em).total_seconds())

    return min(candidatas, key=distancia).autor


@dataclass(frozen=True)
class Autoria:
    fonte: FonteNotas = field(repr=False)
    agentes: Collection[str] = field(repr=False)

    def __post_init__(self) -> None:
        if not nomes_dos_agentes(self.agentes):
            raise ValueError("a lista de agentes da GEX está vazia")

    def notas(self, codigos: frozenset[str]) -> tuple[NotaClassificada, ...]:
        if not codigos:
            return ()
        return classificar_notas(self.fonte.buscar(codigos), nomes_dos_agentes(self.agentes))
