import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from typing import Any

import httpx

from athena.agentes.medidor import Gasto, contar, gasto_da_falha, medido
from athena.agentes.modelos import Entrada, Falta, SaidaPedido
from athena.agentes.regras import codigos_citados
from athena.eventos.medicao import Medicao
from athena.ferramentas.contratos import (
    EntradaBuscaPedido,
    EntradaFicha,
    EntradaRastreio,
    FichaPedido,
    PedidoEncontrado,
    Rastreio,
)
from athena.ferramentas.conversa import mensagens_em_ordem
from athena.ferramentas.ficha import lake_ficha_pedido, montar_ficha
from athena.ferramentas.pedidos import procurar
from athena.ferramentas.rastreio import FonteRastreios, lake_rastreio
from athena.fila import MAX_TENTATIVAS
from athena.ia.openrouter import ErroModelo
from athena.identificacao.extracao import MODELOS, Candidatos, extrair
from athena.identificacao.identificar import Conversa, Identificacao, Vinculo
from athena.identificacao.janela import normalizar_codigo
from athena.identificacao.pedidos import Chaves, FontePedidos, Grupo
from athena.identificacao.resumo import FonteVendas, montar_resumo
from athena.identificacao.vinculo import perguntar_vinculo
from athena.lake.executor import ate
from athena.sensor.consulta import Sensor
from athena.sensor.estado import Msg

logger = logging.getLogger("athena.fluxo")

PRAZO = 36.0
CONSULTAS_JUNTAS = 3
MAX_FICHAS = 6
TENTATIVAS = 2
ESPERA = 12.0
FORA = SaidaPedido(situacao="indisponivel")


class LakeForaDoAr(Exception):
    pass


@dataclass(frozen=True)
class Fontes:
    pedidos: FontePedidos | None = None
    vendas: FonteVendas | None = None
    rastreios: FonteRastreios | None = None


@dataclass(frozen=True)
class FonteVigiada:
    fonte: FontePedidos

    def buscar(self, chaves: Chaves) -> Sequence[Grupo]:
        try:
            return self.fonte.buscar(chaves)
        except Exception as falha:
            logger.warning("Busca de pedidos fora do ar (%s)", type(falha).__name__)
            raise LakeForaDoAr from None


def ou_nada[T](nome: Falta, consultar: Callable[[], T], padrao: T, faltas: list[Falta]) -> T:
    try:
        return consultar()
    except Exception as falha:
        logger.warning("Pedido sem %s consultado (%s)", nome, type(falha).__name__)
        faltas.append(nome)
        return padrao


def fichas_dos_pedidos(
    identificacao: Identificacao, pedidos: Sequence[PedidoEncontrado]
) -> list[FichaPedido]:
    pares = zip(identificacao.pedidos, pedidos[:MAX_FICHAS], strict=False)
    return [montar_ficha(p.grupo, normalizar_codigo(achado.codigo)) for p, achado in pares]


def da_frente(grupo: Grupo, codigo: str) -> bool:
    alvo = normalizar_codigo(codigo)
    return any(
        i.tipo == "front" and normalizar_codigo(i.codigo or "") == alvo for i in grupo.itens
    )


def pedido_principal(
    identificacao: Identificacao, pedidos: Sequence[PedidoEncontrado], citados: set[str]
) -> int | None:
    indices = range(min(len(pedidos), len(identificacao.pedidos), MAX_FICHAS))
    citado = [n for n in indices if normalizar_codigo(pedidos[n].codigo) in citados]
    if citado:
        return citado[0] if len(citado) == 1 else None
    grupos = identificacao.pedidos
    extras = [n for n in indices if not da_frente(grupos[n].grupo, pedidos[n].codigo)]
    return extras[0] if len(extras) == 1 else None


def chaves_da_busca(entrada: Entrada) -> EntradaBuscaPedido | None:
    chaves = (entrada.email, entrada.telefone, entrada.codigo)
    if not any((texto or "").strip() for texto in (*chaves, *(f.texto for f in entrada.falas))):
        return None
    return EntradaBuscaPedido(
        email=entrada.email, telefone=entrada.telefone, codigo=entrada.codigo, falas=entrada.falas
    )


@dataclass(frozen=True)
class Buscador:
    fontes: Fontes
    sensor: Sensor
    chave: str | None = field(repr=False)
    cliente: httpx.Client | None = None

    def __call__(self, entrada: Entrada, medicao: Medicao) -> SaidaPedido:
        fim = time.monotonic() + PRAZO
        return ate(fim, self.buscar, entrada, medicao, fim)

    def buscar(self, entrada: Entrada, medicao: Medicao, fim: float) -> SaidaPedido:
        if self.fontes.pedidos is None:
            return FORA
        busca = chaves_da_busca(entrada)
        if busca is None:
            return SaidaPedido(situacao="sem_chave")
        fonte = FonteVigiada(self.fontes.pedidos)
        falhas: list[ErroModelo] = []
        try:
            saida, identificacao, conversa = procurar(
                busca,
                fonte,
                entrada.mensagem.recebida_em,
                lambda grupo: self.vinculo(entrada, grupo, medicao, fim),
                lambda mensagens: self.extrair(mensagens, medicao, fim, falhas),
            )
            if falhas and saida.status != "encontrado":
                raise falhas[0]
        except LakeForaDoAr:
            return FORA
        except ErroModelo as falha:
            if entrada.tentativa < MAX_TENTATIVAS:
                raise
            logger.warning("Busca de pedidos sem o modelo (%s)", type(falha).__name__)
            return FORA
        faltas: list[Falta] = []
        with ThreadPoolExecutor(CONSULTAS_JUNTAS) as fios:
            ficha = fios.submit(copy_context().run, self.ficha, saida.pedidos, fonte, faltas)
            envios = fios.submit(copy_context().run, self.envios, saida.pedidos)
            resumo = fios.submit(copy_context().run, self.resumo, identificacao, conversa, faltas)
        fichas = fichas_dos_pedidos(identificacao, saida.pedidos)
        principal = ficha.result()
        if principal is None and len(saida.pedidos) > 1:
            citados = set(codigos_citados(entrada.falas))
            n = pedido_principal(identificacao, saida.pedidos, citados)
            principal = fichas[n] if n is not None and n < len(fichas) else None
        lidos = envios.result()
        return SaidaPedido(
            situacao=saida.status,
            pedidos=saida.pedidos,
            ficha=principal,
            fichas=fichas,
            rastreios=self.rastreios(saida.pedidos, lidos, faltas),
            envios={codigo: lido for codigo, lido in lidos.items() if lido is not None},
            nao_consultados=sorted(faltas),
            resumo=resumo.result(),
        )

    def sem_tempo(self, _: Entrada, __: Medicao) -> SaidaPedido:
        logger.warning("Busca de pedidos sem resposta no prazo")
        return FORA

    def vinculo(self, entrada: Entrada, grupo: Grupo, medicao: Medicao, fim: float) -> Vinculo:
        return perguntar_vinculo(
            medido(self.sensor, medicao, fim),
            entrada.mensagem.conversa_id,
            mensagens_em_ordem(entrada.falas),
            entrada.canal,
            entrada.produto,
            grupo,
        )

    def extrair(
        self, mensagens: Sequence[Msg], medicao: Medicao, fim: float, falhas: list[ErroModelo]
    ) -> Candidatos:
        opcoes: dict[str, Any] = {"tentativas": TENTATIVAS, "espera": ESPERA, "prazo": fim}

        def chamar() -> Candidatos:
            return extrair(mensagens, chave=self.chave, cliente=self.cliente, **opcoes)

        def gasto_de(lidos: Candidatos) -> Gasto | None:
            if lidos.falha:
                falhas.append(lidos.falha)
                return gasto_da_falha(lidos.falha, MODELOS[0])
            return lidos.uso.custo_usd, lidos.uso.modelo or MODELOS[0]

        return contar(medicao, MODELOS[0], chamar, gasto_de)

    def ficha(
        self, pedidos: Sequence[PedidoEncontrado], fonte: FontePedidos, faltas: list[Falta]
    ) -> FichaPedido | None:
        if len(pedidos) != 1 or pedidos[0].codigo_incerto:
            return None
        codigo, plataforma = pedidos[0].codigo, pedidos[0].plataforma

        def ler() -> FichaPedido | None:
            pedido = EntradaFicha(codigo=codigo, plataforma=plataforma)
            return lake_ficha_pedido(pedido, fonte).ficha

        return ou_nada("ficha", ler, None, faltas)

    def envios(self, pedidos: Sequence[PedidoEncontrado]) -> dict[str, list[Rastreio] | None]:
        fonte = self.fontes.rastreios
        if fonte is None:
            return {}

        def ler(pedido: PedidoEncontrado) -> list[Rastreio] | None:
            busca = EntradaRastreio(codigo=pedido.codigo, plataforma=pedido.plataforma)
            try:
                saida = lake_rastreio(busca, fonte)
            except Exception as falha:
                logger.warning("Rastreio do pedido sem consulta (%s)", type(falha).__name__)
                return None
            return saida.rastreios if saida.situacao == "pedido_achado" else None

        escolhidos = list(pedidos[:MAX_FICHAS])
        with ThreadPoolExecutor(CONSULTAS_JUNTAS) as fios:
            tarefas = [fios.submit(copy_context().run, ler, pedido) for pedido in escolhidos]
        lidos = (tarefa.result() for tarefa in tarefas)
        return {p.codigo: lido for p, lido in zip(escolhidos, lidos, strict=True)}

    def rastreios(
        self,
        pedidos: Sequence[PedidoEncontrado],
        lidos: dict[str, list[Rastreio] | None],
        faltas: list[Falta],
    ) -> list[Rastreio]:
        if self.fontes.rastreios is None or len(pedidos) != 1 or pedidos[0].codigo_incerto:
            return []
        lido = lidos.get(pedidos[0].codigo)
        if lido is None:
            faltas.append("rastreio")
            return []
        return lido

    def resumo(
        self, identificacao: Identificacao, conversa: Conversa, faltas: list[Falta]
    ) -> dict[str, Any] | None:
        fonte, inicio = self.fontes.vendas, conversa.primeira_mensagem
        if fonte is None:
            return None
        return ou_nada("resumo", lambda: montar_resumo(identificacao, inicio, fonte), None, faltas)
