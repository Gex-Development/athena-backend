import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial

import httpx
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from athena.agentes.carga import carregar_do_chatwoot
from athena.agentes.duplicado import conversa_original, link_da_conversa
from athena.agentes.etapas import Portas
from athena.agentes.medidor import medido
from athena.agentes.modelos import Entrada, GravacaoIncerta, GravacaoRecusada, Irritacao
from athena.agentes.pedido import PRAZO, Buscador, Fontes
from athena.agentes.redacao import Redator
from athena.agentes.resumo import Resumidor
from athena.config.settings import Settings
from athena.eventos.custo import teto_do_contato_estourou
from athena.eventos.medicao import Medicao, irritacoes_anteriores
from athena.eventos.rajada import contato_em_rajada
from athena.ferramentas.chatwoot.escrita import NotaIncerta
from athena.ferramentas.chatwoot.estado import ler_lidos
from athena.ferramentas.chatwoot.gravar import gravar_com
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot
from athena.ferramentas.chatwoot.travas import TravaChatwoot
from athena.ferramentas.classificar import classificar_conversa
from athena.ferramentas.conhecimento import buscar_conhecimento
from athena.ferramentas.contratos import (
    Celula,
    EntradaClassificacao,
    EntradaGravacao,
    Mensagem,
    SaidaClassificacao,
    SaidaGravacao,
)
from athena.ferramentas.planilhas.acervo import acervo_de
from athena.ferramentas.planilhas.ficha import fichas_do_produto, texto_da_ficha
from athena.ferramentas.regras import MENSAGENS_DE_IRRITACAO_SUBINDO, remetente_de_sistema
from athena.ferramentas.sinais import medir_sinais
from athena.fila import Item
from athena.lake.executor import criar_executor
from athena.lake.pedidos import PedidosDoLake
from athena.lake.rastreios import RastreiosDoLake
from athena.lake.vendas import VendasDoLake
from athena.sensor import catalogo
from athena.sensor.consulta import Sensor
from athena.sensor.cortes import certificados
from athena.sensor.memoria import Memoria

logger = logging.getLogger("athena.worker")

PRAZO_DO_PEDIDO = PRAZO + 2.0
PRAZO_DA_REDACAO = 111.0
PRAZO_DAS_IRRITACOES = 3.0
PRAZO_DO_RESUMO = 20.0
DO_CONTEUDO = {"atributo_desconhecido", "atributo_invalido", "dado_pessoal", "nota_invalida"}


@dataclass(frozen=True)
class Ligacoes:
    portas: Portas
    carregar: Callable[[Item], Awaitable[Entrada]]
    versao_catalogo: str


def em_fio[**P, R](funcao: Callable[P, R]) -> Callable[P, Awaitable[R]]:
    async def rodar(*args: P.args, **campos: P.kwargs) -> R:
        return await asyncio.to_thread(funcao, *args, **campos)

    return rodar


def com_prazo[**P, R](
    funcao: Callable[P, R], segundos: float, sem_tempo: Callable[P, R]
) -> Callable[P, Awaitable[R]]:
    async def rodar(*args: P.args, **campos: P.kwargs) -> R:
        try:
            async with asyncio.timeout(segundos) as prazo:
                return await em_fio(funcao)(*args, **campos)
        except TimeoutError:
            if not prazo.expired():
                raise
        return sem_tempo(*args, **campos)

    return rodar


@dataclass(frozen=True)
class Ligador:
    settings: Settings
    engine: Engine
    sensor: Sensor
    chatwoot: httpx.Client | None = field(default=None, repr=False)

    def classificar(self, entrada: EntradaClassificacao, medicao: Medicao) -> SaidaClassificacao:
        return classificar_conversa(entrada, medido(self.sensor, medicao))

    def medir(self, entrada: EntradaClassificacao, medicao: Medicao) -> Irritacao:
        com_ameaca = self.settings.ler_ameaca_disputa
        lida = medir_sinais(entrada, medido(self.sensor, medicao), com_ameaca)
        return Irritacao(
            irritacao=lida.irritacao.irritacao,
            confianca=lida.irritacao.confianca,
            ameaca_disputa=lida.ameaca_disputa,
            celula=lida.celula,
        )

    def irritacoes(self, entrada: Entrada) -> list[int | None] | None:
        conversa, quantas = entrada.mensagem.conversa_id, MENSAGENS_DE_IRRITACAO_SUBINDO - 1
        try:
            return irritacoes_anteriores(self.engine, conversa, entrada.fila_id, quantas)
        except SQLAlchemyError as falha:
            logger.warning("Irritações anteriores não lidas (%s)", type(falha).__name__)
            return None

    def irritacoes_sem_tempo(self, entrada: Entrada) -> None:
        logger.warning("Irritações anteriores não lidas (prazo)")

    def gravar(self, entrada: EntradaGravacao) -> SaidaGravacao:
        try:
            return gravar_com(self.settings, self.engine, entrada, self.chatwoot)
        except NotaIncerta:
            logger.warning("Nota incerta na conversa %s", entrada.conversa_id)
            raise GravacaoIncerta from None
        except TravaChatwoot as trava:
            logger.warning("Nota recusada na conversa %s (%s)", entrada.conversa_id, trava.motivo)
            motivo = trava.motivo
        if motivo == "mensagem_publica":
            raise GravacaoIncerta
        if motivo in DO_CONTEUDO:
            raise GravacaoRecusada
        return SaidaGravacao(gravados=[])

    def lidos(self, conversa_id: int) -> dict[str, str]:
        return ler_lidos(self.engine, conversa_id)

    def teto_estourou(self, contato_id: int) -> bool:
        return teto_do_contato_estourou(self.engine, self.settings, contato_id)

    def em_rajada(self, mensagem: Mensagem) -> bool:
        ids = mensagem.contato_id, mensagem.conversa_id
        return contato_em_rajada(self.engine, self.settings, *ids)

    def original(self, entrada: Entrada) -> tuple[int, str] | None:
        conversa = conversa_original(self.engine, entrada)
        return (conversa, link_da_conversa(self.settings, conversa)) if conversa else None

    def de_sistema(self, email: str | None) -> bool:
        return remetente_de_sistema(email, self.settings.sistemas)


def criar_sensor(engine: Engine, chave: str | None, cliente: httpx.Client | None) -> Sensor:
    lido = catalogo.carregar()
    return Sensor(
        lido,
        lambda: certificados(engine, lido.perguntas),
        chave,
        cliente,
        engine and Memoria(engine),
    )


def ficha_com(
    settings: Settings, engine: Engine, http: httpx.Client | None
) -> Callable[[str], str] | None:
    acervo = acervo_de(settings, engine, http)
    if acervo is None:
        return None
    return lambda produto: texto_da_ficha(fichas_do_produto(acervo, produto, quantas=1))


def fontes_do_lake(settings: Settings) -> Fontes:
    lake = criar_executor(settings)
    if lake is None:
        return Fontes()
    return Fontes(PedidosDoLake(lake), VendasDoLake(lake), RastreiosDoLake(lake))


def ligar(
    settings: Settings,
    engine: Engine,
    fontes: Fontes | None = None,
    ia: httpx.Client | None = None,
    chatwoot: httpx.Client | None = None,
    planilhas: httpx.Client | None = None,
) -> Ligacoes | None:
    chave = (settings.openrouter_api_key or "").strip()
    if not chave:
        logger.error("Portas sem ligação: falta ATHENA_OPENROUTER_API_KEY")
        return None
    try:
        leitor = ClienteLeitura(settings, chatwoot)
    except FalhaChatwoot as falha:
        logger.error("Portas sem ligação: %s", falha)
        return None
    fontes = fontes or fontes_do_lake(settings)
    if fontes.pedidos is None:
        logger.warning("Lake sem ligação: todo pedido sai como não consultado")
    if not settings.chatwoot_escrita:
        logger.warning("Escrita no Chatwoot desligada: nenhuma nota será gravada")
    sensor = criar_sensor(engine, chave, ia)
    ligador = Ligador(settings, engine, sensor, chatwoot)
    buscador = Buscador(fontes, sensor, chave, ia)
    redator = Redator(engine, sensor.catalogo, chave, ia, ficha_com(settings, engine, planilhas))
    resumidor = Resumidor(engine, chave, ia)
    portas = Portas(
        classificar=em_fio(ligador.classificar),
        buscar_pedido=com_prazo(buscador, PRAZO_DO_PEDIDO, buscador.sem_tempo),
        medir=em_fio(ligador.medir),
        irritacoes=com_prazo(
            ligador.irritacoes, PRAZO_DAS_IRRITACOES, ligador.irritacoes_sem_tempo
        ),
        conhecimento=em_fio(buscar_conhecimento),
        redigir=com_prazo(redator, PRAZO_DA_REDACAO, redator.sem_tempo),
        gravar=em_fio(ligador.gravar),
        lidos=em_fio(ligador.lidos),
        teto_estourou=em_fio(ligador.teto_estourou),
        em_rajada=em_fio(ligador.em_rajada),
        original=em_fio(ligador.original),
        de_sistema=ligador.de_sistema,
        resumir=com_prazo(resumidor, PRAZO_DO_RESUMO, resumidor.sem_tempo),
    )
    times = {time: Celula(nome) for nome, time in settings.times_do_chatwoot.items()}
    link = partial(link_da_conversa, settings)
    marcas = settings.etiquetas_48h, settings.caixas_de_sms, times, link
    carregar = em_fio(lambda item: carregar_do_chatwoot(leitor, item, *marcas))
    return Ligacoes(portas, carregar, sensor.catalogo.versao)
