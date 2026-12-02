import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text

from athena.config.painel import gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.eventos.medidas import CUSTO, SEM_CUSTO, inicio_do_dia_utc
from athena.ia.openrouter import ErroModelo, consumo_do_dia

logger = logging.getLogger("athena.eventos")

CHAVE_FATURA = "eventos.fatura"
DIAS_GUARDADOS = 92
TOLERANCIA_USD = 0.05
TOLERANCIA_PCT = 0.05
ESTIMADO_SEM_CUSTO_USD = Decimal("0.01")
CONTATO = text(
    f"SELECT COALESCE(round(sum({CUSTO}), 9), 0) AS gasto, "
    f"COALESCE(sum({SEM_CUSTO}), 0) AS sem_custo FROM athena.eventos "
    "WHERE dados->>'contato' = :contato AND em_utc >= :inicio"
)
PRAZO_DA_TRAVA = "30s"
LIMITAR = text("SELECT set_config('lock_timeout', :prazo, true)")
TRAVAR = text("SELECT pg_advisory_xact_lock(hashtext(:trava))")
DIA = text(
    f"SELECT COALESCE(round(sum({CUSTO}), 9), 0) AS gasto, "
    f"COALESCE(sum({SEM_CUSTO}), 0) AS sem_custo FROM athena.eventos "
    "WHERE em_utc >= :inicio AND em_utc < :fim"
)


class Conferencia(BaseModel):
    registradoUsd: float
    openrouterUsd: float
    chamadasSemCusto: int
    bate: bool
    conferidoEm: datetime


class Conferencias(BaseModel):
    dias: dict[date, Conferencia] = {}


def teto_do_contato_estourou(engine: Engine, settings: Settings, contato_id: int) -> bool:
    parametros = {"contato": str(contato_id), "inicio": inicio_do_dia_utc()}
    with engine.connect() as conexao:
        gasto, sem_custo = conexao.execute(CONTATO, parametros).one()
    return gasto + sem_custo * ESTIMADO_SEM_CUSTO_USD >= settings.teto_contato_usd


def conferir_fatura(
    engine: Engine,
    settings: Settings,
    consultar: Callable[[str | None], float] = consumo_do_dia,
) -> None:
    inicio, consultado = inicio_do_dia_utc(), datetime.now(UTC)
    try:
        cobrado = consultar((settings.openrouter_api_key or "").strip() or None)
    except ErroModelo as falha:
        logger.warning("Fatura do dia não conferida (%s)", type(falha).__name__)
        return
    if inicio_do_dia_utc() != inicio:
        return
    parametros = {"inicio": inicio, "fim": inicio + timedelta(days=1)}
    tolerancia = round(max(TOLERANCIA_USD, TOLERANCIA_PCT * cobrado), 9)
    with engine.begin() as conexao:
        conexao.execute(LIMITAR, {"prazo": PRAZO_DA_TRAVA})
        conexao.execute(TRAVAR, {"trava": CHAVE_FATURA})
        dias = listar_conferencias(conexao)
        anterior = dias.get(inicio.date())
        if anterior and anterior.conferidoEm > consultado:
            return
        gasto, sem_custo = conexao.execute(DIA, parametros).one()
        registrado = float(gasto)
        dias[inicio.date()] = Conferencia(
            registradoUsd=registrado,
            openrouterUsd=cobrado,
            chamadasSemCusto=sem_custo,
            bate=round(abs(cobrado - registrado), 9) <= tolerancia,
            conferidoEm=consultado,
        )
        recentes = dict(sorted(dias.items())[-DIAS_GUARDADOS:])
        gravar_configuracao(conexao, CHAVE_FATURA, Conferencias(dias=recentes), "rotina")


def listar_conferencias(
    banco: Engine | Connection, de: date = date.min, ate: date = date.max
) -> dict[date, Conferencia]:
    guardadas = ler_configuracao(banco, CHAVE_FATURA, Conferencias) or Conferencias()
    return {dia: c for dia, c in sorted(guardadas.dias.items()) if de <= dia <= ate}
