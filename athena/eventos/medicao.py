import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Self

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from athena.eventos.registro import TipoEvento, registrar
from athena.ia.openrouter import ErroBloqueante

logger = logging.getLogger("athena.eventos")
MEDIDOS = ("passo", "contato", "chamadasIa", "custoUsd", "semCusto", "modelo", "dadosRecusados")
RECUSA = {"dadosRecusados": True}
MAIOR_CUSTO_USD = 10_000
NAO_E_NUMERO = (TypeError, ValueError, OverflowError)
IRRITACOES = text(
    "SELECT irritacao FROM (SELECT DISTINCT ON (dados->>'fila') id, dados->'irritacao' AS irritacao"
    " FROM athena.eventos WHERE conversa_id = :conversa AND tipo = 'passo'"
    " AND dados->>'passo' = 'risco' AND dados->>'fila' <> :fila"
    " ORDER BY dados->>'fila', id DESC) AS por_mensagem ORDER BY id DESC LIMIT :quantas"
)


class Passo(StrEnum):
    ENTRADA = "entrada"
    GUARDA = "guarda"
    CLASSIFICACAO = "classificacao"
    PEDIDO = "pedido"
    RISCO = "risco"
    CONHECIMENTO = "conhecimento"
    OFERTA = "oferta"
    REDACAO = "redacao"
    CHECAGEM = "checagem"
    DECISAO = "decisao"
    GRAVACAO = "gravacao"
    CHAT = "chat"
    FLUXO = "fluxo"


def custo_valido(custo: Any) -> float | None:
    try:
        valor = float(custo)
    except NAO_E_NUMERO:
        return None
    return valor if 0 <= valor < MAIOR_CUSTO_USD and not isinstance(custo, bool) else None


def e_grave(falha: BaseException) -> bool:
    if isinstance(falha, BaseExceptionGroup):
        return any(e_grave(interna) for interna in falha.exceptions)
    return isinstance(falha, ErroBloqueante)


@dataclass(kw_only=True)
class Medicao:
    passo: Passo
    versao_catalogo: str = field(repr=False)
    conversa_id: int | None
    contato_id: int | None = field(default=None, repr=False)
    tipo: TipoEvento = TipoEvento.PASSO
    dados: dict[str, Any] = field(default_factory=dict, repr=False)
    duracao_ms: int | None = field(default=None, init=False)
    custo_usd: float | None = field(default=None, init=False)
    chamadas_ia: int = field(default=0, init=False)
    sem_custo: int = field(default=0, init=False)
    modelo: str | None = field(default=None, init=False, repr=False)
    falha: dict[str, Any] = field(default_factory=dict, init=False)
    evento_id: int | None = field(default=None, init=False)
    _inicio: float | None = field(default=None, init=False, repr=False)

    def __enter__(self) -> Self:
        if self._inicio is not None or self.evento_id is not None:
            raise RuntimeError("cada medição vale para um passo só")
        self._inicio = time.monotonic()
        return self

    def __exit__(self, _classe: object, falha: BaseException | None, _rastro: object) -> None:
        self.duracao_ms = round((time.monotonic() - self._inicio) * 1000)
        if falha is not None:
            self.tipo = TipoEvento.FALHOU
            self.dados = {}
            self.falha = {"erro": type(falha).__name__, "grave": e_grave(falha)}

    def somar_ia(self, custo_usd: float | None, modelo: str | None) -> None:
        if self.evento_id is not None:
            raise RuntimeError("a medição já foi gravada")
        self.chamadas_ia += 1
        if isinstance(modelo, str) and modelo.strip():
            self.modelo = modelo
        custo = custo_valido(custo_usd)
        if custo is None:
            self.sem_custo += 1
        else:
            self.custo_usd = (self.custo_usd or 0.0) + custo

    def base(self) -> dict[str, Any]:
        campos = {"passo": self.passo.value, "custoUsd": self.custo_usd}
        campos |= {"chamadasIa": self.chamadas_ia or None, "semCusto": self.sem_custo or None}
        return self.falha | {chave: valor for chave, valor in campos.items() if valor is not None}

    def com_contato(self) -> dict[str, Any]:
        return self.base() | ({} if self.contato_id is None else {"contato": self.contato_id})

    def completo(self) -> dict[str, Any]:
        if not isinstance(self.dados, dict):
            raise ValueError("os dados do passo precisam ser um objeto")
        extras = {chave: valor for chave, valor in self.dados.items() if chave not in MEDIDOS}
        return extras | ({"modelo": self.modelo} if self.modelo else {}) | self.com_contato()


def gravar_medicao(engine: Engine, medicao: Medicao) -> int | None:
    if medicao.evento_id is not None:
        return medicao.evento_id
    if medicao._inicio is not None and medicao.duracao_ms is None:
        raise RuntimeError("a medição ainda está aberta")
    tipo, versao, passo = medicao.tipo, medicao.versao_catalogo, medicao.passo.value
    minimo = tipo if tipo == TipoEvento.FALHOU else TipoEvento.PASSO
    tentativas = (
        (tipo, versao, medicao.completo),
        (tipo, versao, lambda: medicao.com_contato() | RECUSA),
        (minimo, None, lambda: medicao.base() | RECUSA),
    )
    try:
        for tipo, versao, montar in tentativas:
            try:
                medicao.evento_id = registrar(
                    engine,
                    medicao.conversa_id,
                    tipo,
                    versao_catalogo=versao,
                    duracao_ms=medicao.duracao_ms,
                    dados=montar(),
                )
                return medicao.evento_id
            except ValueError:
                logger.warning("Dados do passo %s recusados no evento", passo)
    except SQLAlchemyError as falha:
        logger.error("Evento do passo %s não gravado (%s)", passo, type(falha).__name__)
    return None


def irritacoes_anteriores(
    engine: Engine, conversa_id: int, fila_id: int, quantas: int
) -> list[int | None]:
    parametros = {"conversa": conversa_id, "fila": str(fila_id), "quantas": quantas}
    with engine.connect() as conexao:
        lidas = conexao.execute(IRRITACOES, parametros).scalars().all()
    return [lida if isinstance(lida, int) else None for lida in lidas]
