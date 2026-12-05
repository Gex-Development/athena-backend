import asyncio
import logging
import signal
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial

from sqlalchemy import Engine

from athena.agentes.fluxo import atender
from athena.agentes.ligacoes import Ligacoes, ligar
from athena.agentes.modelos import Entrada, EntradaRecusada, GravacaoIncerta
from athena.agentes.passo import Execucao, FalhaDoPasso, interrompida
from athena.config.banco import get_engine
from athena.config.logs import configurar_logs
from athena.config.settings import Settings, get_settings
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento
from athena.ferramentas.contratos import EntradaGravacao, SaidaGravacao
from athena.fila import (
    MAX_TENTATIVAS,
    Item,
    abrir_gravacao,
    concluir,
    devolver,
    fechar_gravacao,
    ja_classificada,
    recuperar_vencidas,
    reivindicar,
    soltar,
)

logger = logging.getLogger("athena.worker")

VAGAS = 2
FIOS = 8
OCIOSO = 1.0
FORA_DO_AR = 5.0
INTERVALO_DE_RECUPERACAO = 30.0
PRAZO_DA_CARGA = 20.0
PRAZO_DO_FLUXO = 315.0
ESPERA_DA_PARADA = 8.0
POSSE_VENCIDA = "PosseVencida"
JA_CLASSIFICADA = {"motivo": "ja_classificada"}


class PossePerdida(Exception):
    pass


@dataclass(frozen=True)
class Oficina:
    engine: Engine
    caixas: frozenset[int]
    ligacoes: Ligacoes
    escrevendo: set[int] = field(default_factory=set)
    janela: int = 0

    async def anotar(self, medicao: Medicao) -> int | None:
        return await asyncio.to_thread(gravar_medicao, self.engine, medicao)

    async def anotar_item(
        self, item: Item, passo: Passo, tipo: TipoEvento, **campos: object
    ) -> None:
        dados = {"fila": item.id, "tentativa": item.tentativas, **campos}
        versao, conversa = self.ligacoes.versao_catalogo, item.conversa_id
        medicao = Medicao(passo=passo, versao_catalogo=versao, conversa_id=conversa, dados=dados)
        medicao.tipo = tipo
        await self.anotar(medicao)

    async def anotar_falha(self, item: Item, falha: FalhaDoPasso, grave: bool) -> None:
        await self.anotar_item(item, falha.passo, TipoEvento.FALHOU, erro=falha.erro, grave=grave)

    async def anotar_morte(self, item: Item, falha: FalhaDoPasso, motivo: str) -> None:
        logger.error("Item %s morreu (%s)", item.id, falha)
        if not falha.grave:
            await self.anotar_falha(item, falha, grave=True)
        await self.anotar_item(item, falha.passo, TipoEvento.DEVOLVIDA_HUMANO, motivo=motivo)


def conferir(entrada: Entrada, item: Item, caixas: frozenset[int]) -> Entrada:
    lida = (entrada.fila_id, entrada.mensagem_id, entrada.mensagem.conversa_id, entrada.caixa_id)
    pedida = (item.id, item.mensagem_id, item.conversa_id, item.caixa_id)
    if lida != pedida or entrada.caixa_id not in caixas:
        raise EntradaRecusada
    return entrada


async def carregar(oficina: Oficina, item: Item) -> Entrada:
    async with asyncio.timeout(PRAZO_DA_CARGA) as prazo:
        entrada = await oficina.ligacoes.carregar(item)
    if prazo.expired():
        raise TimeoutError
    return conferir(entrada, item, oficina.caixas)


async def gravar_uma_vez(oficina: Oficina, item: Item, nota: EntradaGravacao) -> SaidaGravacao:
    oficina.escrevendo.add(item.id)
    if not await asyncio.to_thread(abrir_gravacao, oficina.engine, item):
        raise PossePerdida
    try:
        saida = await oficina.ligacoes.portas.gravar(nota)
    except Exception as falha:
        if not interrompida() and not isinstance(falha, GravacaoIncerta):
            await asyncio.to_thread(fechar_gravacao, oficina.engine, item, False)
        raise
    gravou = "nota_privada" in saida.gravados
    await asyncio.to_thread(fechar_gravacao, oficina.engine, item, gravou)
    return saida


async def rodar(oficina: Oficina, item: Item, execucao: Execucao, entrada: Entrada) -> str:
    portas = replace(oficina.ligacoes.portas, gravar=partial(gravar_uma_vez, oficina, item))
    async with asyncio.timeout(PRAZO_DO_FLUXO):
        return await atender(portas, execucao, entrada)


def motivo_da_morte(item: Item, definitiva: bool = False, erro: str | None = None) -> str:
    if definitiva:
        return "entrada_recusada"
    incerta = erro == GravacaoIncerta.__name__ or item.tentativas < MAX_TENTATIVAS
    return "gravacao_incerta" if incerta else "tentativas"


async def devolver_item(
    oficina: Oficina, item: Item, falha: FalhaDoPasso, definitiva: bool
) -> None:
    logger.warning("Item %s falhou (%s)", item.id, falha)
    estado = await asyncio.to_thread(
        devolver, oficina.engine, item, falha.passo.value, falha.erro, definitiva=definitiva
    )
    if estado == "morta":
        await oficina.anotar_morte(item, falha, motivo_da_morte(item, definitiva, falha.erro))
    elif estado and falha.grave is None:
        await oficina.anotar_falha(item, falha, grave=False)


async def processar(oficina: Oficina, item: Item) -> None:
    passo, falha, definitiva = Passo.ENTRADA, None, False
    ultima = item.tentativas >= MAX_TENTATIVAS
    execucao = Execucao(oficina.ligacoes.versao_catalogo, oficina.anotar, ultima)
    try:
        if await asyncio.to_thread(ja_classificada, oficina.engine, item):
            barrada = Passo.GUARDA, TipoEvento.BARRADA_FLOOD
            await oficina.anotar_item(item, *barrada, **JA_CLASSIFICADA)
            resultado = "barrada"
        else:
            entrada = await carregar(oficina, item)
            passo = Passo.FLUXO
            resultado = await rodar(oficina, item, execucao, entrada)
    except FalhaDoPasso as achada:
        falha = achada
    except asyncio.CancelledError:
        falha = FalhaDoPasso(passo, "CancelledError")
    except Exception as outra:
        falha = FalhaDoPasso(passo, type(outra).__name__)
        definitiva = isinstance(outra, EntradaRecusada)
    if falha and interrompida():
        if not execucao.falha:
            raise asyncio.CancelledError
        falha = execucao.falha
    oficina.escrevendo.add(item.id)
    if falha:
        await devolver_item(oficina, item, falha, definitiva)
    elif await asyncio.to_thread(concluir, oficina.engine, item):
        logger.info("Item %s terminou: %s", item.id, resultado)
    else:
        logger.warning("Item %s terminou depois de perder a posse", item.id)


async def esperar(parar: asyncio.Event, segundos: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(parar.wait(), segundos)


async def soltar_item(oficina: Oficina, item: Item) -> None:
    try:
        await asyncio.to_thread(soltar, oficina.engine, item)
    except Exception as falha:
        logger.error("Item %s não foi solto (%s)", item.id, type(falha).__name__)


async def encerrar(oficina: Oficina, item: Item, tarefa: asyncio.Task[None]) -> None:
    if item.id not in oficina.escrevendo:
        tarefa.cancel()
    await asyncio.wait([tarefa])
    if tarefa.cancelled():
        await soltar_item(oficina, item)
    elif falha := tarefa.exception():
        logger.error("Item %s parou sem desfecho (%s)", item.id, type(falha).__name__)


async def pegar(oficina: Oficina, parar: asyncio.Event) -> bool:
    item = await asyncio.to_thread(reivindicar, oficina.engine, oficina.caixas, oficina.janela)
    if item is None:
        return False
    if item.agrupadas:
        logger.info("Item %s atende %s anterior(es) da conversa", item.id, len(item.agrupadas))
    if parar.is_set():
        await soltar_item(oficina, item)
        return False
    tarefa = asyncio.create_task(processar(oficina, item))
    try:
        await asyncio.wait([tarefa])
    except asyncio.CancelledError:
        await encerrar(oficina, item, tarefa)
        raise
    finally:
        oficina.escrevendo.discard(item.id)
    tarefa.result()
    return True


async def vaga(oficina: Oficina, parar: asyncio.Event) -> None:
    while not parar.is_set():
        try:
            pausa = 0.0 if await pegar(oficina, parar) else OCIOSO
        except Exception as falha:
            logger.error("Fila fora do ar (%s)", type(falha).__name__)
            pausa = FORA_DO_AR
        await esperar(parar, pausa)


async def recuperar(oficina: Oficina, parar: asyncio.Event) -> None:
    while not parar.is_set():
        try:
            mortas = await asyncio.to_thread(
                recuperar_vencidas, oficina.engine, Passo.FLUXO.value, POSSE_VENCIDA
            )
            for item in mortas:
                falha = FalhaDoPasso(Passo.FLUXO, POSSE_VENCIDA)
                await oficina.anotar_morte(item, falha, motivo_da_morte(item))
        except Exception as outra:
            logger.error("Posses vencidas não recuperadas (%s)", type(outra).__name__)
        await esperar(parar, INTERVALO_DE_RECUPERACAO)


async def trabalhar(oficina: Oficina, parar: asyncio.Event) -> None:
    vagas = [asyncio.create_task(vaga(oficina, parar)) for _ in range(VAGAS)]
    tarefas = [*vagas, asyncio.create_task(recuperar(oficina, parar))]
    sinal = asyncio.create_task(parar.wait())
    await asyncio.wait([sinal, *tarefas], return_when=asyncio.FIRST_COMPLETED)
    sozinha = not parar.is_set()
    parar.set()
    _, pendentes = await asyncio.wait(tarefas, timeout=ESPERA_DA_PARADA)
    for tarefa in pendentes & set(vagas):
        tarefa.cancel()
    await asyncio.gather(*tarefas, return_exceptions=True)
    if sozinha:
        raise RuntimeError("Um laço do worker terminou sem pedido de parada")


def impedimento(settings: Settings, ligacoes: Ligacoes | None) -> str | None:
    if not settings.caixas_de_atendimento:
        return "nenhuma caixa em ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO"
    if not (settings.chatwoot_api_token or "").strip():
        return "falta ATHENA_CHATWOOT_API_TOKEN"
    return None if ligacoes else "as portas do fluxo não foram ligadas"


def pedir_parada(laco: asyncio.AbstractEventLoop, parar: asyncio.Event, *_: object) -> None:
    if not laco.is_closed():
        laco.call_soon_threadsafe(parar.set)


async def servir(settings: Settings, engine: Engine, ligacoes: Ligacoes | None) -> None:
    parar, laco = asyncio.Event(), asyncio.get_running_loop()
    laco.set_default_executor(ThreadPoolExecutor(FIOS))
    for sinal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sinal, partial(pedir_parada, laco, parar))
    motivo = impedimento(settings, ligacoes)
    if motivo or ligacoes is None:
        logger.warning("Worker parado: %s", motivo)
        await parar.wait()
        return
    logger.info("Worker atende as caixas %s", sorted(settings.caixas_de_atendimento))
    caixas, janela = settings.caixas_de_atendimento, settings.debounce_segundos
    await trabalhar(Oficina(engine, caixas, ligacoes, janela=janela), parar)


def main(ligar: Callable[[Settings, Engine], Ligacoes | None] = ligar) -> None:
    settings = get_settings()
    configurar_logs(settings.log_level)
    if settings.papel != "worker":
        raise RuntimeError("O worker só sobe com ATHENA_PAPEL=worker")
    engine = get_engine()
    asyncio.run(servir(settings, engine, ligar(settings, engine)))


if __name__ == "__main__":
    main()
