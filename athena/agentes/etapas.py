from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace

from agno.workflow import Parallel
from pydantic import JsonValue

from athena.agentes import regras
from athena.agentes.duplicado import aviso_da_barrada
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
    codigos_do_caso,
    listar_mudancas,
    montar_atributos,
    montar_leitura,
    montar_nota,
)
from athena.agentes.passo import Contexto, Etapa, Execucao, Resumo
from athena.eventos.medicao import Medicao, Passo
from athena.eventos.registro import TipoEvento
from athena.ferramentas.chatwoot import avisos
from athena.ferramentas.chatwoot.estado import nome_da_etiqueta
from athena.ferramentas.contratos import (
    Classificacao,
    Confianca,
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
from athena.ferramentas.regras import guarda_flood
from athena.ia.openrouter import ErroModelo
from athena.identificacao.janela import NOVA_YORK

DO_MOTIVO = frozenset({"ia_motivo", "ia_submotivo", "ia_confianca"})


def sem_motivo[T](campos: dict[str, T]) -> dict[str, T]:
    return {chave: valor for chave, valor in campos.items() if chave not in DO_MOTIVO}


def classificacao_mantida(lidos: Mapping[str, str], lida: Classificacao) -> Classificacao:
    motivo, confianca = lidos.get("ia_motivo") or None, lidos.get("ia_confianca") or ""
    alta = confianca == Confianca.ALTA
    mantida = {
        "motivo": motivo if alta else None,
        "submotivo": lidos.get("ia_submotivo") or None if alta else None,
        "provavel": None if alta else motivo,
        "confianca": Confianca(confianca) if confianca in set(Confianca) else lida.confianca,
    }
    return lida.model_copy(update=mantida)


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
    entrada: Entrada, resumo: dict[str, JsonValue] | None = None, toda: bool = False
) -> EntradaClassificacao:
    return EntradaClassificacao(
        conversa_id=entrada.mensagem.conversa_id,
        canal=entrada.canal,
        falas=entrada.falas if toda else entrada.novas or entrada.falas,
        produto=entrada.produto,
        resumo_pedido=resumo,
    )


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
        if repetida := await self.repetida(entrada, em_rajada, livre=not estourou):
            return repetida
        motivo = "teto_custo" if estourou else None
        return SaidaGuarda(barrada=estourou, motivo=motivo, assinatura=entrada.assinatura)

    async def repetida(self, entrada: Entrada, em_rajada: bool, livre: bool) -> SaidaGuarda | None:
        consulta = entrada.assinatura and livre and not em_rajada
        original = await self.portas.original(entrada) if consulta else None
        if not original and not em_rajada:
            return None
        conversa, link = original or (None, None)
        if not entrada.recentes:
            with suppress(GravacaoRecusada):
                await self.portas.gravar(aviso_da_barrada(entrada, link, em_rajada))
        return SaidaGuarda(
            barrada=True,
            motivo="conversa_duplicada" if original else "rajada_contato",
            assinatura=entrada.assinatura,
            original=conversa,
        )

    async def classificacao(self, contexto: Contexto, medicao: Medicao) -> SaidaClassificacao:
        entrada = contexto.entrada
        lida = await self.portas.classificar(para_o_sensor(entrada), medicao)
        if entrada.novas and regras.sem_razao(lida.classificacao):
            with suppress(ErroModelo):
                toda = await self.portas.classificar(para_o_sensor(entrada, toda=True), medicao)
                melhor = not regras.sem_razao(toda.classificacao)
                lida = toda if melhor or not regras.motivo_confirmado(lida.classificacao) else lida
        return lida

    async def pedido(self, contexto: Contexto, medicao: Medicao) -> SaidaPedido:
        return await self.portas.buscar_pedido(contexto.entrada, medicao)

    def classificar_e_buscar(self, execucao: Execucao) -> Parallel:
        classificacao = Etapa(
            Passo.CLASSIFICACAO, 56, SaidaClassificacao, self.classificacao, resumo_classificacao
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
        caso, trocada = ler_caso(contexto), contexto.entrada.reclassificada
        titulo = avisos.RECLASSIFICACAO if trocada else avisos.TITULO
        decisao = regras.decidir(caso)
        recusada = Decisao(acao="devolvida_humano", motivo="nota_recusada")
        lidos = await self.portas.lidos(contexto.entrada.mensagem.conversa_id)
        mantido = {chave: lidos[chave] for chave in DO_MOTIVO if chave in lidos}
        mantem = trocada and not caso.classificacao.motivo
        leitura = sem_motivo(montar_leitura(caso)) if mantem else montar_leitura(caso)
        mudou = listar_mudancas(lidos, mantido | leitura, toda_prioridade=trocada)
        calada = mudou == [] and not trocada
        resumo = None if calada else await self.portas.resumir(contexto.entrada, medicao)
        atributos = montar_atributos(caso)
        atributos = sem_motivo(atributos) if mantem else atributos
        da_nota = caso
        if mantem and mantido:
            da_nota = replace(caso, classificacao=classificacao_mantida(lidos, caso.classificacao))
        for saida, campos in ((decisao, atributos), (recusada, atributos), (recusada, {})):
            outras = contexto.entrada.outras
            nota = montar_nota(da_nota, decisao, saida is decisao, resumo, titulo, outras)
            nota = anotar_mudancas(nota, mudou)
            gravacao = EntradaGravacao(
                conversa_id=contexto.entrada.mensagem.conversa_id,
                mensagem_id=contexto.entrada.mensagem_id,
                atributos=campos,
                nota_privada=None if calada else nota,
                leitura=leitura,
                etiquetas=regras.etiquetas_de_fila(caso.classificacao),
                rastreios_do_caso=codigos_do_caso(caso),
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
