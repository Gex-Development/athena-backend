import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from athena.agentes.medidor import Gasto, contar, gasto_da_falha, medido
from athena.agentes.modelos import Entrada, SaidaPedido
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
from athena.ferramentas.ficha import lake_ficha_pedido
from athena.ferramentas.pedidos import procurar
from athena.ferramentas.rastreio import FonteRastreios, lake_rastreio
from athena.fila import MAX_TENTATIVAS
from athena.ia.openrouter import ErroModelo
from athena.identificacao.extracao import MODELOS, Candidatos, extrair
from athena.identificacao.identificar import Conversa, Identificacao, Vinculo
from athena.identificacao.pedidos import Chaves, FontePedidos, Grupo
from athena.identificacao.resumo import FonteVendas, montar_resumo
from athena.identificacao.vinculo import perguntar_vinculo
from athena.sensor.consulta import Sensor
from athena.sensor.estado import Msg

logger = logging.getLogger("athena.fluxo")

PRAZO = 36.0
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


def ou_nada[T](nome: str, consultar: Callable[[], T], padrao: T) -> T:
    try:
        return consultar()
    except Exception as falha:
        logger.warning("%s fora do ar (%s)", nome, type(falha).__name__)
        return padrao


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
        if self.fontes.pedidos is None:
            return FORA
        busca = chaves_da_busca(entrada)
        if busca is None:
            return SaidaPedido(situacao="sem_chave")
        fonte, fim = FonteVigiada(self.fontes.pedidos), time.monotonic() + PRAZO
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
        return SaidaPedido(
            situacao=saida.status,
            pedidos=saida.pedidos,
            ficha=self.ficha(saida.pedidos, fonte),
            rastreios=self.rastreios(saida.pedidos),
            resumo=self.resumo(identificacao, conversa),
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

    def ficha(self, pedidos: Sequence[PedidoEncontrado], fonte: FontePedidos) -> FichaPedido | None:
        if len(pedidos) != 1 or pedidos[0].codigo_incerto:
            return None
        codigo, plataforma = pedidos[0].codigo, pedidos[0].plataforma

        def ler() -> FichaPedido | None:
            pedido = EntradaFicha(codigo=codigo, plataforma=plataforma)
            return lake_ficha_pedido(pedido, fonte).ficha

        return ou_nada("Ficha do pedido", ler, None)

    def rastreios(self, pedidos: Sequence[PedidoEncontrado]) -> list[Rastreio]:
        fonte = self.fontes.rastreios
        if fonte is None or len(pedidos) != 1 or pedidos[0].codigo_incerto:
            return []
        codigo, plataforma = pedidos[0].codigo, pedidos[0].plataforma

        def ler() -> list[Rastreio]:
            pedido = EntradaRastreio(codigo=codigo, plataforma=plataforma)
            return lake_rastreio(pedido, fonte).rastreios

        return ou_nada("Rastreio", ler, [])

    def resumo(self, identificacao: Identificacao, conversa: Conversa) -> dict[str, Any] | None:
        fonte, inicio = self.fontes.vendas, conversa.primeira_mensagem
        if fonte is None:
            return None
        nome = "Resumo do pedido"
        return ou_nada(nome, lambda: montar_resumo(identificacao, inicio, fonte), None)
