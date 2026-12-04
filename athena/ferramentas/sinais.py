import logging
from collections.abc import Iterable
from datetime import datetime, timedelta

from athena.ferramentas.contratos import (
    Celula,
    Confianca,
    EntradaClassificacao,
    Fala,
    SaidaCelula,
    SaidaIrritacao,
    SaidaSinais,
)
from athena.ferramentas.conversa import mensagens_em_ordem
from athena.ia.openrouter import ErroBloqueante, ErroModelo
from athena.sensor.celula import CODIGO, estado_da_celula, pergunta_da_celula
from athena.sensor.consulta import Consulta, Sensor
from athena.sensor.estado import limpar, montar

logger = logging.getLogger("athena.sinais")

HORA = timedelta(hours=1)
PERGUNTA_DA_IRRITACAO = "A4"
PERGUNTA_DA_AMEACA = "A5"
RESPOSTAS_DA_AMEACA = {"sim": True, "nao": False}
CELULA_DA_OPCAO = {"backoffice": Celula.BKO, "retencao": Celula.RETENCAO, "sac": Celula.SAC}


def mensagens_na_ultima_hora(falas: Iterable[Fala], agora: datetime) -> int:
    if agora.utcoffset() is None:
        raise ValueError("informe o horário atual com fuso")
    idades = [agora - fala.em_utc for fala in falas if fala.autor == "cliente"]
    return sum(timedelta(0) <= idade < HORA for idade in idades)


def abrir_no_alvo(entrada: EntradaClassificacao, sensor: Sensor) -> Consulta | None:
    mensagens = mensagens_em_ordem(entrada.falas)
    do_cliente = [i for i, m in enumerate(mensagens) if m.autor == "cliente" and limpar(m.texto)]
    if not do_cliente:
        return None
    estado = montar(
        mensagens, do_cliente[-1], entrada.canal, entrada.produto, entrada.resumo_pedido
    )
    return sensor.abrir(entrada.conversa_id, estado)


def irritacao_lida(consulta: Consulta | None) -> SaidaIrritacao:
    if consulta is None:
        return SaidaIrritacao(irritacao=None, confianca=Confianca.INDEFINIDO, custo_usd=0.0)
    resposta = consulta.perguntar(PERGUNTA_DA_IRRITACAO)
    nivel = None if resposta.confianca == Confianca.INDEFINIDO else resposta.opcao
    return SaidaIrritacao(
        irritacao=None if nivel is None else int(nivel) + 1,
        confianca=resposta.confianca,
        custo_usd=resposta.custo_usd,
    )


def ameaca_lida(consulta: Consulta) -> bool | None:
    try:
        resposta = consulta.perguntar(PERGUNTA_DA_AMEACA)
    except ErroModelo as falha:
        logger.warning("Ameaça de disputa não lida (%s)", type(falha).__name__)
        return None
    if resposta.confianca == Confianca.INDEFINIDO:
        return None
    return RESPOSTAS_DA_AMEACA.get(resposta.opcao or "")


def celula_lida(entrada: EntradaClassificacao, sensor: Sensor) -> SaidaCelula:
    mensagens = mensagens_em_ordem(entrada.falas)
    estado = estado_da_celula(mensagens, entrada.canal)
    if estado is None:
        return SaidaCelula()
    pergunta = pergunta_da_celula()
    aberta = sensor.abrir(entrada.conversa_id, estado)
    try:
        resposta = aberta.perguntar_avulsa(CODIGO, pergunta.para_jev(), pergunta.cortes)
    except ErroBloqueante:
        raise
    except ErroModelo as falha:
        logger.warning("Célula não lida (%s)", type(falha).__name__)
        return SaidaCelula()
    do_cliente = sum(m.autor == "cliente" and bool(limpar(m.texto)) for m in mensagens)
    return SaidaCelula(
        celula=CELULA_DA_OPCAO.get(resposta.opcao or ""),
        confianca=resposta.confianca,
        seguinte=do_cliente > 1,
    )


def medir_irritacao(entrada: EntradaClassificacao, sensor: Sensor) -> SaidaIrritacao:
    return irritacao_lida(abrir_no_alvo(entrada, sensor))


def medir_sinais(entrada: EntradaClassificacao, sensor: Sensor, com_ameaca: bool) -> SaidaSinais:
    consulta = abrir_no_alvo(entrada, sensor)
    irritacao = irritacao_lida(consulta)
    ameaca = ameaca_lida(consulta) if consulta and com_ameaca else None
    celula = celula_lida(entrada, sensor)
    return SaidaSinais(irritacao=irritacao, ameaca_disputa=ameaca, celula=celula)
