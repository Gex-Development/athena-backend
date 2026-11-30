import json
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from athena.eventos.medidas import (
    conversas_mais_caras,
    inicio_do_dia_utc,
    medir_passos,
    medir_totais,
)
from tests import test_eventos

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
INICIO = datetime(2026, 11, 20, tzinfo=UTC)
FIM = INICIO + timedelta(days=2)


def evento(engine, em, tipo="passo", conversa=1, duracao=None, **dados):
    with engine.begin() as conexao:
        conexao.execute(
            text(
                "INSERT INTO athena.eventos (conversa_id, tipo, em_utc, duracao_ms, dados) "
                "VALUES (:c, :t, :em, :d, CAST(:dados AS jsonb))"
            ),
            {"c": conversa, "t": tipo, "em": em, "d": duracao, "dados": json.dumps(dados)},
        )


def test_dia_vira_a_meia_noite_utc():
    brasilia = timezone(timedelta(hours=-3))

    assert inicio_do_dia_utc(datetime(2026, 11, 27, 22, 0, tzinfo=brasilia)) == datetime(
        2026, 11, 28, tzinfo=UTC
    )
    assert inicio_do_dia_utc(datetime(2026, 11, 27, 20, 59, tzinfo=brasilia)) == datetime(
        2026, 11, 27, tzinfo=UTC
    )


@precisa_banco
def test_p95_de_cada_passo_conta_falha_a_parte(engine):
    for n in range(1, 21):
        evento(engine, INICIO, duracao=n * 100, passo="redacao")
    evento(engine, INICIO, "falhou", duracao=90000, passo="redacao")
    evento(engine, INICIO, "falhou", duracao=10, passo="pedido")
    evento(engine, INICIO, "recebida", duracao=8)
    evento(engine, INICIO, "feedback")
    evento(engine, FIM, duracao=1, passo="redacao")
    evento(engine, INICIO - timedelta(seconds=1), duracao=1, passo="redacao")

    pedido, recebida, redacao = medir_passos(engine, INICIO, FIM)

    assert (pedido.falhas, pedido.p50Ms, pedido.p95Ms) == (1, None, None)
    assert (pedido.passo, pedido.execucoes) == ("pedido", 1)
    assert (recebida.passo, recebida.p95Ms) == ("recebida", 8)
    assert (redacao.execucoes, redacao.falhas) == (21, 1)
    assert redacao.p50Ms == pytest.approx(1050)
    assert redacao.p95Ms == pytest.approx(1905)


@precisa_banco
def test_totais_somam_o_periodo_e_separam_os_dias_em_utc(engine):
    segundo_dia = INICIO + timedelta(days=1)
    evento(engine, segundo_dia - timedelta(seconds=1), custoUsd=0.1)
    evento(engine, segundo_dia, custoUsd=0.25, semCusto=2)
    evento(engine, segundo_dia, "barrada_flood")
    evento(engine, segundo_dia, "falhou", conversa=None)
    evento(engine, FIM, custoUsd=9)
    evento(engine, INICIO, "classificada", confianca="alta")
    evento(engine, INICIO, "classificada", confianca="a_confirmar")
    evento(engine, INICIO, "classificada")
    evento(engine, INICIO, "classificada", confianca=None)

    totais, dias = medir_totais(engine, INICIO, FIM)

    assert [d.dia for d in dias] == [date(2026, 11, 20), date(2026, 11, 21)]
    assert [d.custoIaUsd for d in dias] == pytest.approx([0.1, 0.25])
    assert totais.custoIaUsd == pytest.approx(0.35)
    assert (totais.chamadasSemCusto, totais.falhas, totais.barradasFlood) == (2, 1, 1)
    assert totais.pctConfiancaAlta == pytest.approx(0.5)
    assert dias[1].pctConfiancaAlta is None


@precisa_banco
def test_latencia_vai_do_recebimento_ao_primeiro_desfecho_da_conversa(engine):
    evento(engine, INICIO, "recebida", conversa=1)
    evento(engine, INICIO + timedelta(seconds=1), "sugerida", conversa=2)
    evento(engine, INICIO + timedelta(seconds=10), "recebida", conversa=1)
    evento(engine, INICIO + timedelta(seconds=20), "sugerida", conversa=1)
    evento(engine, INICIO + timedelta(seconds=90), "enviada", conversa=1)
    evento(engine, INICIO + timedelta(hours=1), "recebida", conversa=3)
    evento(engine, INICIO + timedelta(hours=1), "passo", conversa=3)

    totais, _ = medir_totais(engine, INICIO, FIM)

    assert totais.latenciaP95Seg == pytest.approx(19.5)
    assert (totais.conversas, totais.devolvidasHumano) == (2, 0)


@precisa_banco
@pytest.mark.parametrize("desfecho", ["sugerida", "enviada", "devolvida_humano"])
def test_desfecho_depois_do_periodo_conta_na_latencia_e_nao_na_soma(engine, desfecho):
    devolvidas = int(desfecho == "devolvida_humano")
    evento(engine, FIM - timedelta(seconds=10), "recebida", conversa=1)
    evento(engine, FIM + timedelta(seconds=30), desfecho, conversa=1)

    totais, _ = medir_totais(engine, INICIO, FIM)
    seguinte, _ = medir_totais(engine, FIM, FIM + timedelta(days=1))

    assert (totais.latenciaP95Seg, totais.devolvidasHumano) == (pytest.approx(40), 0)
    assert (seguinte.latenciaP95Seg, seguinte.devolvidasHumano) == (None, devolvidas)


@precisa_banco
def test_periodo_vazio_nao_quebra_e_nao_inventa_numero(engine):
    totais, dias = medir_totais(engine, INICIO, FIM)

    assert dias == []
    assert totais.conversas == 0
    assert totais.custoIaUsd == 0
    assert totais.latenciaP95Seg is None
    assert medir_passos(engine, INICIO, FIM) == []
    assert conversas_mais_caras(engine, INICIO, FIM) == []


@precisa_banco
def test_canal_filtra_a_conversa_inteira(engine):
    evento(engine, INICIO, "recebida", conversa=1, canal="email")
    evento(engine, INICIO, conversa=1, custoUsd=0.2)
    evento(engine, INICIO, "recebida", conversa=2, canal="sms")
    evento(engine, INICIO, conversa=2, custoUsd=0.7)
    evento(engine, INICIO, conversa=None, custoUsd=3, passo="chat")

    totais, _ = medir_totais(engine, INICIO, FIM, "email")

    assert totais.conversas == 1
    assert totais.custoIaUsd == pytest.approx(0.2)


@precisa_banco
def test_conversas_mais_caras_em_ordem_e_com_limite(engine):
    evento(engine, INICIO, conversa=1, custoUsd=0.1)
    evento(engine, INICIO, conversa=1, custoUsd=0.2)
    evento(engine, INICIO, conversa=2, custoUsd=0.25)
    evento(engine, INICIO, conversa=3)
    evento(engine, INICIO, conversa=None, custoUsd=5, passo="chat")

    caras = conversas_mais_caras(engine, INICIO, FIM)

    assert [(c.conversaId, round(c.custoIaUsd, 4)) for c in caras] == [(1, 0.3), (2, 0.25)]
    assert len(conversas_mais_caras(engine, INICIO, FIM, limite=1)) == 1


@precisa_banco
@pytest.mark.parametrize("ruim", ["caro", None, True, -5, [5], {}])
def test_custo_ilegivel_nao_derruba_as_contas_e_aparece_como_sem_custo(engine, ruim):
    evento(engine, INICIO, conversa=1, custoUsd=ruim)
    evento(engine, INICIO, conversa=2, custoUsd=0.0)
    evento(engine, INICIO, conversa=3, semCusto=ruim)

    totais, _ = medir_totais(engine, INICIO, FIM)

    assert (totais.custoIaUsd, totais.chamadasSemCusto) == (0, 1)
    evento(engine, INICIO, conversa=4, semCusto=3_000_000_000)
    assert medir_totais(engine, INICIO, FIM)[0].chamadasSemCusto == 3_000_000_001
    assert [c.conversaId for c in conversas_mais_caras(engine, INICIO, FIM)] == [2]


@pytest.mark.parametrize("medir", [medir_passos, medir_totais, conversas_mais_caras])
def test_periodo_sem_fuso_e_recusado(medir):
    for inicio, fim in ((INICIO.replace(tzinfo=None), FIM), (INICIO, FIM.replace(tzinfo=None))):
        with pytest.raises(ValueError, match="com fuso"):
            medir(None, inicio, fim)
