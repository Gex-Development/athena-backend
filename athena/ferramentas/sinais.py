from collections.abc import Iterable
from datetime import datetime, timedelta

from athena.ferramentas.contratos import Confianca, EntradaClassificacao, Fala, SaidaIrritacao
from athena.ferramentas.conversa import mensagens_em_ordem
from athena.sensor.consulta import Sensor
from athena.sensor.estado import limpar, montar

HORA = timedelta(hours=1)


def mensagens_na_ultima_hora(falas: Iterable[Fala], agora: datetime) -> int:
    if agora.utcoffset() is None:
        raise ValueError("informe o horário atual com fuso")
    idades = [agora - fala.em_utc for fala in falas if fala.autor == "cliente"]
    return sum(timedelta(0) <= idade < HORA for idade in idades)


def medir_irritacao(entrada: EntradaClassificacao, sensor: Sensor) -> SaidaIrritacao:
    mensagens = mensagens_em_ordem(entrada.falas)
    do_cliente = [i for i, m in enumerate(mensagens) if m.autor == "cliente" and limpar(m.texto)]
    if not do_cliente:
        return SaidaIrritacao(irritacao=None, confianca=Confianca.INDEFINIDO, custo_usd=0.0)
    estado = montar(
        mensagens, do_cliente[-1], entrada.canal, entrada.produto, entrada.resumo_pedido
    )
    resposta = sensor.abrir(entrada.conversa_id, estado).perguntar("A4")
    nivel = None if resposta.confianca == Confianca.INDEFINIDO else resposta.opcao
    return SaidaIrritacao(
        irritacao=None if nivel is None else int(nivel) + 1,
        confianca=resposta.confianca,
        custo_usd=resposta.custo_usd,
    )
