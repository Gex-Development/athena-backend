from collections.abc import Iterable, Sequence, Set
from dataclasses import dataclass
from datetime import date, datetime

from athena.agentes.modelos import Avaliacao, Decisao, Irritacao, Rascunho, SaidaOferta, SaidaPedido
from athena.ferramentas.celula import MOTIVO_DE_ACOMPANHAMENTO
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
    PedidoEncontrado,
    SaidaChecagem,
)
from athena.ferramentas.regras import (
    CELULA_POR_MOTIVO,
    ETIQUETA_DE_FRAUDE,
    MOTIVOS_SO_HUMANO,
    PESO_DA_CELULA,
    calcular_risco,
    caso_de_fraude,
    checar_resposta,
    definir_celula,
    definir_oferta,
    irritacao_subindo,
)
from athena.identificacao.janela import normalizar_codigo
from athena.sensor import estado

IRRITACAO_ALTA = 4
SEM_RAZAO = frozenset({"cancelamento_sem_motivo", "sem_demanda"})


@dataclass(frozen=True)
class Caso:
    classificacao: Classificacao
    pedido: SaidaPedido
    avaliacao: Avaliacao
    oferta: Oferta | None
    rascunho: Rascunho
    checagem: SaidaChecagem
    citados: Set[str] = frozenset()


def so_humano(classificacao: Classificacao) -> bool:
    return not MOTIVOS_SO_HUMANO.isdisjoint({classificacao.motivo, classificacao.provavel})


def motivo_confirmado(lida: Classificacao) -> bool:
    return lida.confianca == Confianca.ALTA and lida.motivo in CELULA_POR_MOTIVO


def sem_razao(lida: Classificacao) -> bool:
    return not motivo_confirmado(lida) or lida.motivo in SEM_RAZAO


def minutos_sem_resposta(falas: Iterable[Fala], agora: datetime) -> float:
    inicio = agora
    for fala in reversed(sorted(falas, key=lambda dita: dita.em_utc)):
        if fala.autor != "cliente":
            break
        inicio = fala.em_utc
    return max((agora - inicio).total_seconds() / 60, 0.0)


def etiquetas_de_fila(classificacao: Classificacao) -> list[str]:
    return [ETIQUETA_DE_FRAUDE] if caso_de_fraude(classificacao) else []


def avaliar(
    classificacao: Classificacao,
    ficha: FichaPedido | None,
    medida: Irritacao,
    espera: float,
    anteriores: Sequence[int | None] | None = None,
    gravada: Celula | None = None,
) -> Avaliacao:
    lida = None if medida.confianca == Confianca.INDEFINIDO else medida.irritacao
    celula = medida.celula.celula if medida.celula.confianca == Confianca.ALTA else None
    do_motivo = definir_celula(classificacao.motivo, classificacao.submotivo)
    if celula and medida.celula.seguinte:
        sem_motivo = celula == Celula.SAC and classificacao.motivo is None
        if sem_motivo or PESO_DA_CELULA[celula] < PESO_DA_CELULA.get(do_motivo, 0):
            celula = None
    risco = calcular_risco(
        EntradaRisco(
            classificacao=classificacao,
            ficha=ficha,
            irritacao=lida,
            minutos_sem_resposta=espera,
            ameaca_disputa=medida.ameaca_disputa,
            irritacao_subindo=irritacao_subindo(lida, anteriores),
            celula_lida=celula,
            celula_gravada=gravada,
        )
    )
    irritado = medida.confianca == Confianca.ALTA and (lida or 0) >= IRRITACAO_ALTA
    celula_lida = celula is not None and risco.celula == celula
    return Avaliacao(risco=risco, irritacao=lida, irritado=irritado, celula_lida=celula_lida)


def no_time_do_analista(avaliacao: Avaliacao, celula: Celula | None) -> Avaliacao:
    if celula is None:
        return avaliacao
    risco = avaliacao.risco.model_copy(update={"celula": celula})
    return avaliacao.model_copy(update={"risco": risco, "celula_lida": False})


def escolher_oferta(
    classificacao: Classificacao,
    avaliacao: Avaliacao,
    ficha: FichaPedido | None,
    recusas: int | None,
    dia: date,
) -> SaidaOferta:
    if ficha is None:
        return SaidaOferta(sem_oferta="sem_ficha")
    sem_oferta = not classificacao.motivo or classificacao.motivo == MOTIVO_DE_ACOMPANHAMENTO
    do_motivo = definir_celula(classificacao.motivo, classificacao.submotivo)
    if sem_oferta or do_motivo != Celula.RETENCAO:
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
    fora_da_garantia = ficha.garantia_ate is None or dia > ficha.garantia_ate
    humano = oferta.precisa_humano or recusas is None or fora_da_garantia
    return SaidaOferta(oferta=oferta.model_copy(update={"precisa_humano": humano}))


def conferir(
    rascunho: Rascunho, canal: Canal, oferta: Oferta | None, ficha: FichaPedido | None
) -> SaidaChecagem:
    if rascunho.texto is None:
        return SaidaChecagem(aprovada=False, problemas=rascunho.problemas)
    saida = checar_resposta(
        EntradaChecagem(texto=rascunho.texto, canal=canal, oferta=oferta, ficha=ficha),
        rascunho.valores_conhecidos,
    )
    problemas = [*rascunho.problemas, *saida.problemas]
    return SaidaChecagem(aprovada=not problemas, problemas=problemas)


def codigos_citados(falas: Iterable[Fala]) -> Set[str]:
    textos = [estado.limpar(fala.texto) for fala in falas if fala.autor == "cliente"]
    return {normalizar_codigo(c) for texto in textos for c in estado.PEDIDO.findall(texto)}


def codigos_de(pedidos: Iterable[PedidoEncontrado]) -> set[str]:
    codigos = (c for p in pedidos for c in (p.codigo, p.grupo, *p.codigos_do_grupo))
    return set(map(normalizar_codigo, codigos))


def citou_outro(pedido: SaidaPedido, citados: Set[str]) -> bool:
    envios = {normalizar_codigo(r.codigo_rastreio or "") for r in pedido.rastreios}
    return bool(pedido.pedidos) and not citados <= codigos_de(pedido.pedidos) | envios


def achados_pelo_codigo(pedidos: Iterable[PedidoEncontrado]) -> list[PedidoEncontrado]:
    return [p for p in pedidos if p.como_achou == "codigo" and not p.codigo_incerto]


def confirmados(pedidos: Sequence[PedidoEncontrado], citados: Set[str]) -> bool:
    pelo_codigo = achados_pelo_codigo(pedidos)
    bate = bool(citados & codigos_de(pelo_codigo))
    return all(p.permite_automatico or (bate and p in pelo_codigo) for p in pedidos)


def pedido_incerto(pedido: SaidaPedido, citados: Set[str] = frozenset()) -> bool:
    ficha = pedido.ficha
    chaves = {(p.plataforma, c) for p in pedido.pedidos for c in (p.codigo, *p.codigos_do_grupo)}
    return (
        pedido.situacao in ("ambiguo", "indisponivel")
        or bool(pedido.nao_consultados)
        or not confirmados(pedido.pedidos, citados)
        or (ficha is not None and (ficha.plataforma, ficha.codigo) not in chaves)
        or citou_outro(pedido, citados)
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
        "pedido": pedido_incerto(caso.pedido, caso.citados),
        "aviso": rascunho.falta is not None,
    }
    motivo = next((razao for razao, vale in razoes.items() if vale), "ok")
    return Decisao(acao="sugerida" if motivo == "ok" else "devolvida_humano", motivo=motivo)
