import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass

from agno.workflow import Parallel
from pydantic import JsonValue

from athena.agentes import regras
from athena.agentes.duplicado import aviso_da_barrada, com_o_p0_mantido, prioridade_da_original
from athena.agentes.encaminhamento import encaminhar
from athena.agentes.modelos import (
    Avaliacao,
    Decisao,
    Entrada,
    GravacaoRecusada,
    Irritacao,
    PedidoDeTexto,
    Rascunho,
    SaidaGuarda,
    SaidaOferta,
    SaidaPedido,
)
from athena.agentes.nota import (
    anotar_mudancas,
    listar_mudancas,
    montar_atributos,
    montar_leitura,
    montar_nota,
)
from athena.agentes.passo import Contexto, Etapa, Execucao, Resumo
from athena.eventos.medicao import Medicao, Passo
from athena.eventos.registro import TipoEvento
from athena.ferramentas.chatwoot.estado import nome_da_etiqueta
from athena.ferramentas.contratos import (
    Classificacao,
    EntradaClassificacao,
    EntradaConhecimento,
    EntradaFlood,
    EntradaGravacao,
    Mensagem,
    SaidaChecagem,
    SaidaClassificacao,
    SaidaConhecimento,
    SaidaGravacao,
)
from athena.ferramentas.mascara import NOME_DO_CLIENTE, sem_contato, sem_nome
from athena.ferramentas.regras import guarda_flood
from athena.identificacao.janela import NOVA_YORK

logger = logging.getLogger("athena.agentes")

DO_MOTIVO = frozenset({"ia_motivo", "ia_submotivo", "ia_confianca"})


def sem_motivo[T](campos: dict[str, T]) -> dict[str, T]:
    return {chave: valor for chave, valor in campos.items() if chave not in DO_MOTIVO}


async def sem_resumo(_: Entrada, __: Medicao) -> str | None:
    return None


@dataclass(frozen=True)
class Portas:
    classificar: Callable[[EntradaClassificacao, Medicao], Awaitable[SaidaClassificacao]]
    buscar_pedido: Callable[[Entrada, Medicao], Awaitable[SaidaPedido]]
    medir: Callable[[EntradaClassificacao, Medicao], Awaitable[Irritacao]]
    irritacoes: Callable[[Entrada], Awaitable[list[int | None] | None]]
    conhecimento: Callable[[EntradaConhecimento], Awaitable[SaidaConhecimento]]
    redigir: Callable[[PedidoDeTexto, Medicao], Awaitable[Rascunho]]
    gravar: Callable[[EntradaGravacao], Awaitable[SaidaGravacao]]
    lidos: Callable[[int], Awaitable[dict[str, str]]]
    teto_estourou: Callable[[int], Awaitable[bool]]
    em_rajada: Callable[[Mensagem], Awaitable[bool]]
    original: Callable[[Entrada], Awaitable[tuple[int, str] | None]]
    de_sistema: Callable[[str | None], bool] = lambda _: False
    resumir: Callable[[Entrada, Medicao], Awaitable[str | None]] = sem_resumo


def para_o_sensor(
    entrada: Entrada, resumo: dict[str, JsonValue] | None = None
) -> EntradaClassificacao:
    return EntradaClassificacao(
        conversa_id=entrada.mensagem.conversa_id,
        canal=entrada.canal,
        falas=[
            fala.model_copy(update={"texto": sem_contato(fala.texto, entrada.nome)})
            for fala in entrada.novas or entrada.falas
        ],
        produto=entrada.produto,
        resumo_pedido=resumo,
    )


def fala_anterior(entrada: Entrada) -> str:
    atual = entrada.mensagem.texto
    do_cliente = [f.texto for f in entrada.falas if f.autor == "cliente" and f.texto != atual]
    return do_cliente[-1] if do_cliente else ""


def ler_classificacao(contexto: Contexto) -> Classificacao:
    return contexto.ler(Passo.CLASSIFICACAO, SaidaClassificacao).classificacao


def ler_caso(contexto: Contexto) -> regras.Caso:
    return regras.Caso(
        classificacao=ler_classificacao(contexto),
        pedido=contexto.ler(Passo.PEDIDO, SaidaPedido),
        avaliacao=contexto.ler(Passo.RISCO, Avaliacao),
        oferta=contexto.ler(Passo.OFERTA, SaidaOferta).oferta,
        rascunho=contexto.ler(Passo.REDACAO, Rascunho),
        checagem=contexto.ler(Passo.CHECAGEM, SaidaChecagem),
        citados=regras.codigos_citados(contexto.entrada.falas),
    )


def resumo_classificacao(saida: SaidaClassificacao) -> Resumo:
    campos = {"motivo", "submotivo", "provavel", "confianca"}
    dados = saida.classificacao.model_dump(mode="json", include=campos)
    return TipoEvento.CLASSIFICADA, dados | {"falhaDoSubmotivo": saida.falha_do_submotivo}


def resumo_pedido(saida: SaidaPedido) -> Resumo:
    dados = {"situacao": saida.situacao, "pedidos": len(saida.pedidos)}
    return TipoEvento.PEDIDO_BUSCADO, dados | {"ficha": saida.ficha is not None}


class Etapas:
    def __init__(self, portas: Portas) -> None:
        self.portas = portas

    async def guarda(self, contexto: Contexto, _: Medicao) -> SaidaGuarda:
        entrada = contexto.entrada
        if entrada.celula_48h:
            return SaidaGuarda(barrada=True, motivo="celula_48h")
        flood = guarda_flood(EntradaFlood(mensagem=entrada.mensagem), entrada.recentes)
        if flood.barrada:
            return SaidaGuarda(barrada=True, motivo=flood.motivo)
        if self.portas.de_sistema(entrada.email):
            return SaidaGuarda(barrada=False)
        em_rajada = await self.portas.em_rajada(entrada.mensagem)
        estourou = not em_rajada and await self.portas.teto_estourou(entrada.mensagem.contato_id)
        if estourou is not False:
            return SaidaGuarda(barrada=estourou, motivo="teto_custo")
        if repetida := await self.repetida(entrada, em_rajada):
            return repetida
        return SaidaGuarda(barrada=False, duplicado_sem_checagem=entrada.duplicado_sem_checagem)

    async def repetida(self, entrada: Entrada, em_rajada: bool) -> SaidaGuarda | None:
        original = await self.portas.original(entrada)
        if not original and not em_rajada:
            return None
        conversa, link = original or (None, None)
        if not entrada.recentes:
            na_original = bool(em_rajada and conversa and await self.p0_na_original(conversa))
            with suppress(GravacaoRecusada):
                await self.portas.gravar(aviso_da_barrada(entrada, link, em_rajada, na_original))
        return SaidaGuarda(
            barrada=True,
            motivo="conversa_duplicada" if original else "rajada_contato",
            original=conversa,
        )

    async def p0_na_original(self, conversa: int) -> bool:
        try:
            feita = await self.portas.gravar(prioridade_da_original(conversa))
        except Exception as falha:
            logger.warning("P0 sem gravar na conversa %s (%s)", conversa, type(falha).__name__)
            return False
        return "ia_prioridade" in feita.gravados

    async def classificacao(self, contexto: Contexto, medicao: Medicao) -> SaidaClassificacao:
        return await self.portas.classificar(para_o_sensor(contexto.entrada), medicao)

    async def pedido(self, contexto: Contexto, medicao: Medicao) -> SaidaPedido:
        return await self.portas.buscar_pedido(contexto.entrada, medicao)

    def classificar_e_buscar(self, execucao: Execucao) -> Parallel:
        classificacao = Etapa(
            Passo.CLASSIFICACAO, 30, SaidaClassificacao, self.classificacao, resumo_classificacao
        )
        pedido = Etapa(Passo.PEDIDO, 40, SaidaPedido, self.pedido, resumo_pedido)
        return Parallel(*map(execucao.montar, (classificacao, pedido)), name="classificar_e_buscar")

    async def risco(self, contexto: Contexto, medicao: Medicao) -> Avaliacao:
        entrada, classificacao = contexto.entrada, ler_classificacao(contexto)
        pedido = contexto.ler(Passo.PEDIDO, SaidaPedido)
        medida = await self.portas.medir(para_o_sensor(entrada, pedido.resumo), medicao)
        espera = regras.minutos_sem_resposta(entrada.falas, entrada.mensagem.recebida_em)
        anteriores = await self.portas.irritacoes(entrada)
        do_analista = entrada.time_do_analista
        gravada = None if do_analista else entrada.celula_gravada
        lida = regras.avaliar(classificacao, pedido.ficha, medida, espera, anteriores, gravada)
        return regras.no_time_do_analista(lida, do_analista)

    async def conhecimento(self, contexto: Contexto, _: Medicao) -> SaidaConhecimento:
        classificacao = ler_classificacao(contexto)
        pedido = EntradaConhecimento(
            pergunta=contexto.entrada.mensagem.texto,
            motivo=classificacao.motivo or classificacao.provavel,
            anterior=fala_anterior(contexto.entrada),
        )
        return await self.portas.conhecimento(pedido)

    async def oferta(self, contexto: Contexto, _: Medicao) -> SaidaOferta:
        return regras.escolher_oferta(
            ler_classificacao(contexto),
            contexto.ler(Passo.RISCO, Avaliacao),
            contexto.ler(Passo.PEDIDO, SaidaPedido).ficha,
            contexto.entrada.recusas_anteriores,
            contexto.entrada.mensagem.recebida_em.astimezone(NOVA_YORK).date(),
        )

    async def redacao(self, contexto: Contexto, medicao: Medicao) -> Rascunho:
        classificacao = ler_classificacao(contexto)
        pedido = PedidoDeTexto(
            entrada=contexto.entrada,
            classificacao=classificacao,
            pedido=contexto.ler(Passo.PEDIDO, SaidaPedido),
            avaliacao=contexto.ler(Passo.RISCO, Avaliacao),
            oferta=contexto.ler(Passo.OFERTA, SaidaOferta).oferta,
            trechos=contexto.ler(Passo.CONHECIMENTO, SaidaConhecimento).trechos,
        )
        return await self.portas.redigir(pedido, medicao)

    async def checagem(self, contexto: Contexto, _: Medicao) -> SaidaChecagem:
        return regras.conferir(
            contexto.ler(Passo.REDACAO, Rascunho),
            contexto.entrada.canal,
            contexto.ler(Passo.OFERTA, SaidaOferta).oferta,
            contexto.ler(Passo.PEDIDO, SaidaPedido).ficha,
        )

    async def decisao(self, contexto: Contexto, medicao: Medicao) -> Decisao:
        trocada = contexto.entrada.reclassificada
        lidos = await self.portas.lidos(contexto.entrada.mensagem.conversa_id)
        caso = com_o_p0_mantido(ler_caso(contexto), lidos)
        decisao = regras.decidir(caso)
        recusada = Decisao(acao="devolvida_humano", motivo="nota_recusada")
        mantido = {chave: lidos[chave] for chave in DO_MOTIVO if chave in lidos}
        mantem = trocada and not caso.classificacao.motivo
        leitura = sem_motivo(montar_leitura(caso)) if mantem else montar_leitura(caso)
        resumo = await self.portas.resumir(contexto.entrada, medicao) if trocada else None
        mudou = listar_mudancas(lidos, mantido | leitura, toda_prioridade=trocada)
        calada = mudou == [] and not trocada
        atributos = montar_atributos(caso)
        atributos = sem_motivo(atributos) if mantem else atributos
        for saida, campos in ((decisao, atributos), (recusada, atributos), (recusada, {})):
            nota = montar_nota(caso, decisao, completa=saida is decisao, resumo=resumo)
            nota = sem_nome(anotar_mudancas(nota, mudou), contexto.entrada.nome, NOME_DO_CLIENTE)
            gravacao = EntradaGravacao(
                conversa_id=contexto.entrada.mensagem.conversa_id,
                mensagem_id=contexto.entrada.mensagem_id,
                reclassificada=trocada,
                atributos=campos,
                nota_privada=None if calada else nota,
                leitura=leitura,
                etiquetas=regras.etiquetas_de_fila(caso.classificacao),
                rastreios_do_caso=[
                    r.codigo_rastreio for r in caso.pedido.rastreios if r.codigo_rastreio
                ],
            )
            gravacao = encaminhar(gravacao, contexto.entrada, caso)
            try:
                feita = await self.portas.gravar(gravacao)
            except GravacaoRecusada:
                continue
            if "nota_privada" in feita.gravados:
                return saida
            feitos = {*feita.gravados, *feita.preservados_do_humano}
            if calada and (saida is recusada or feitos):
                if feitos.issuperset(map(nome_da_etiqueta, gravacao.etiquetas)):
                    return Decisao(acao="sem_mudanca", motivo=decisao.motivo)
                return Decisao(acao="devolvida_humano", motivo="sem_etiqueta")
            break
        return Decisao(acao="devolvida_humano", motivo="sem_nota")
