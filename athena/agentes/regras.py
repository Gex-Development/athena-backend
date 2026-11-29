from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from athena.agentes.modelos import Avaliacao, Decisao, Irritacao, Rascunho, SaidaOferta, SaidaPedido
from athena.ferramentas.contratos import (
    Canal,
    Celula,
    Classificacao,
    Confianca,
    EntradaChecagem,
    EntradaOferta,
    EntradaRisco,
    Fala,
    FichaPedido,
    Oferta,
    SaidaChecagem,
)
from athena.ferramentas.regras import (
    CELULA_POR_MOTIVO,
    MOTIVOS_SO_HUMANO,
    calcular_risco,
    checar_resposta,
    definir_oferta,
)

HORA = timedelta(hours=1)
IRRITACAO_ALTA = 4
SEM_IRRITACAO_LIDA = 1


@dataclass(frozen=True)
class Caso:
    classificacao: Classificacao
    pedido: SaidaPedido
    avaliacao: Avaliacao
    oferta: Oferta | None
    rascunho: Rascunho
    checagem: SaidaChecagem


def so_humano(classificacao: Classificacao) -> bool:
    return not MOTIVOS_SO_HUMANO.isdisjoint({classificacao.motivo, classificacao.provavel})


def motivo_confirmado(lida: Classificacao) -> bool:
    return lida.confianca == Confianca.ALTA and lida.motivo in CELULA_POR_MOTIVO


def mensagens_na_hora(falas: Iterable[Fala], agora: datetime) -> int:
    return sum(f.autor == "cliente" and agora - f.em_utc < HORA for f in falas)


def avaliar(
    classificacao: Classificacao, ficha: FichaPedido | None, medida: Irritacao, na_hora: int
) -> Avaliacao:
    lida = None if medida.confianca == Confianca.INDEFINIDO else medida.irritacao
    risco = calcular_risco(
        EntradaRisco(
            classificacao=classificacao,
            ficha=ficha,
            irritacao=lida or SEM_IRRITACAO_LIDA,
            mensagens_ultima_hora=na_hora,
        )
    )
    irritado = medida.confianca == Confianca.ALTA and (lida or 0) >= IRRITACAO_ALTA
    return Avaliacao(risco=risco, irritacao=lida, irritado=irritado)


def escolher_oferta(
    classificacao: Classificacao,
    avaliacao: Avaliacao,
    ficha: FichaPedido | None,
    recusas: int | None,
) -> SaidaOferta:
    if ficha is None:
        return SaidaOferta(sem_oferta="sem_ficha")
    if not classificacao.motivo or avaliacao.risco.celula != Celula.RETENCAO:
        return SaidaOferta(sem_oferta="motivo")
    if ficha.desfecho != "sem_estorno":
        return SaidaOferta(sem_oferta="ja_estornado")
    pedido = EntradaOferta(
        motivo=classificacao.motivo,
        ficha=ficha,
        recusas_anteriores=recusas or 0,
        irritado=avaliacao.irritado,
    )
    oferta = definir_oferta(pedido)
    humano = oferta.precisa_humano or recusas is None
    return SaidaOferta(oferta=oferta.model_copy(update={"precisa_humano": humano}))


def conferir(
    rascunho: Rascunho, canal: Canal, oferta: Oferta | None, ficha: FichaPedido | None
) -> SaidaChecagem:
    if rascunho.texto is None:
        return SaidaChecagem(aprovada=False, problemas=rascunho.problemas)
    saida = checar_resposta(
        EntradaChecagem(texto=rascunho.texto, canal=canal, oferta=oferta, ficha=ficha)
    )
    problemas = [*rascunho.problemas, *saida.problemas]
    return SaidaChecagem(aprovada=not problemas, problemas=problemas)


def pedido_incerto(pedido: SaidaPedido) -> bool:
    ficha = pedido.ficha
    chaves = {(p.plataforma, c) for p in pedido.pedidos for c in (p.codigo, *p.codigos_do_grupo)}
    return (
        pedido.situacao in ("ambiguo", "indisponivel")
        or not all(p.permite_automatico for p in pedido.pedidos)
        or (ficha is not None and (ficha.plataforma, ficha.codigo) not in chaves)
    )


def oferta_de_uma_pessoa(oferta: Oferta | None) -> bool:
    return oferta is not None and (oferta.precisa_humano or oferta.valor_usd <= 0)


def decidir(caso: Caso) -> Decisao:
    lida, rascunho = caso.classificacao, caso.rascunho
    razoes = {
        "so_humano": so_humano(lida) or rascunho.sem_texto == "so_humano",
        "falta_dado": rascunho.sem_texto == "falta_dado",
        "checagem": rascunho.texto is None or not caso.checagem.aprovada,
        "sem_confianca": not motivo_confirmado(lida),
        "oferta": oferta_de_uma_pessoa(caso.oferta),
        "pedido": pedido_incerto(caso.pedido),
    }
    motivo = next((razao for razao, vale in razoes.items() if vale), "ok")
    return Decisao(acao="sugerida" if motivo == "ok" else "devolvida_humano", motivo=motivo)
