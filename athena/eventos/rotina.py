import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine, text

from athena.config.banco import get_engine
from athena.config.settings import Settings, get_settings
from athena.eventos.custo import conferir_fatura
from athena.eventos.registro import apagar_antigos

logger = logging.getLogger("athena.rotina")

type Tarefa = Callable[[Engine, Settings], None]

TRAVA = "athena.rotina"
INTERVALO = 300.0
ESPERA_PARADA = 5.0


def expurgar(engine: Engine, settings: Settings) -> None:
    apagados = apagar_antigos(engine, settings.eventos_retencao_dias)
    if apagados:
        logger.info("Expurgo apagou %s eventos", apagados)


TAREFAS: tuple[Tarefa, ...] = (expurgar, conferir_fatura)


def tique(engine: Engine, settings: Settings, tarefas: Sequence[Tarefa] = TAREFAS) -> bool:
    with engine.begin() as conexao:
        livre = conexao.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtext(:trava))"), {"trava": TRAVA}
        ).scalar_one()
        if not livre:
            return False
        for tarefa in tarefas:
            try:
                tarefa(engine, settings)
            except Exception as falha:
                logger.error("Rotina %s falhou (%s)", tarefa.__name__, type(falha).__name__)
    return True


def laco(parar: threading.Event) -> None:
    while not parar.is_set():
        try:
            tique(get_engine(), get_settings())
        except Exception as falha:
            logger.error("Rotina não rodou (%s)", type(falha).__name__)
        parar.wait(INTERVALO)


@asynccontextmanager
async def vida(_: FastAPI) -> AsyncIterator[None]:
    if not get_settings().producao:
        yield
        return
    parar = threading.Event()
    fio = threading.Thread(target=laco, args=(parar,), name="athena-rotina", daemon=True)
    fio.start()
    try:
        yield
    finally:
        parar.set()
        await asyncio.to_thread(fio.join, ESPERA_PARADA)
