import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import Engine

from athena.agentes.etapas import Portas
from athena.agentes.fluxo import atender
from athena.agentes.modelos import Entrada, EntradaRecusada
from athena.agentes.passo import Execucao, FalhaDoPasso, interrompida
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento
from athena.fila import MAX_TENTATIVAS, Item, concluir, devolver

logger = logging.getLogger("athena.worker")

PRAZO_DA_CARGA = 20.0
PRAZO_DO_FLUXO = 280.0


@dataclass(frozen=True)
class Ligacoes:
    portas: Portas
    carregar: Callable[[Item], Awaitable[Entrada]]
    versao_catalogo: str


@dataclass(frozen=True)
class Oficina:
    engine: Engine
    caixas: frozenset[int]
    ligacoes: Ligacoes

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


async def rodar(oficina: Oficina, item: Item, entrada: Entrada) -> str:
    ultima = item.tentativas >= MAX_TENTATIVAS
    execucao = Execucao(oficina.ligacoes.versao_catalogo, oficina.anotar, ultima)
    async with asyncio.timeout(PRAZO_DO_FLUXO):
        return await atender(oficina.ligacoes.portas, execucao, entrada)


async def devolver_item(
    oficina: Oficina, item: Item, falha: FalhaDoPasso, definitiva: bool
) -> None:
    logger.warning("Item %s falhou (%s)", item.id, falha)
    estado = await asyncio.to_thread(
        devolver, oficina.engine, item, falha.passo.value, falha.erro, definitiva=definitiva
    )
    if estado == "morta":
        motivo = "entrada_recusada" if definitiva else "tentativas"
        await oficina.anotar_morte(item, falha, motivo)
    elif estado and falha.grave is None:
        await oficina.anotar_falha(item, falha, grave=False)


async def processar(oficina: Oficina, item: Item) -> None:
    passo, falha, definitiva = Passo.ENTRADA, None, False
    try:
        entrada = await carregar(oficina, item)
        passo = Passo.FLUXO
        resultado = await rodar(oficina, item, entrada)
    except FalhaDoPasso as achada:
        falha = achada
    except asyncio.CancelledError:
        falha = FalhaDoPasso(passo, "CancelledError")
    except Exception as outra:
        falha = FalhaDoPasso(passo, type(outra).__name__)
        definitiva = isinstance(outra, EntradaRecusada)
    if falha and interrompida():
        raise asyncio.CancelledError
    if falha:
        await devolver_item(oficina, item, falha, definitiva)
    elif await asyncio.to_thread(concluir, oficina.engine, item):
        logger.info("Item %s terminou: %s", item.id, resultado)
    else:
        logger.warning("Item %s terminou depois de perder a posse", item.id)
