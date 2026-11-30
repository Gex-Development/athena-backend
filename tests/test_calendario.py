from datetime import UTC, date, datetime

import pytest

from athena.ferramentas.calendario import (
    calendario_eua,
    dia_util,
    dias_uteis_entre,
    feriados_do_ano,
    hoje_nos_eua,
    somar_dias_uteis,
    transportadora_de,
)

USPS, UPS, UNIUNI = (transportadora_de(nome) for nome in ("USPS", "UPS", "UniUni"))
AGORA = datetime(2026, 10, 16, 15, tzinfo=UTC)


def test_feriados_federais_de_2026_por_regra():
    assert [f.data.isoformat() for f in feriados_do_ano(2026)] == [
        "2026-01-01",
        "2026-01-19",
        "2026-02-16",
        "2026-05-25",
        "2026-06-19",
        "2026-07-03",
        "2026-09-07",
        "2026-10-12",
        "2026-11-11",
        "2026-11-26",
        "2026-12-25",
    ]


def test_natal_de_domingo_e_observado_na_segunda():
    assert date(2022, 12, 26) in {f.data for f in feriados_do_ano(2022)}


@pytest.mark.parametrize(
    ("dia", "transportadora", "esperado"),
    [
        (date(2026, 10, 12), USPS, False),
        (date(2026, 10, 12), UPS, True),
        (date(2026, 11, 26), transportadora_de("FedEx"), False),
        (date(2026, 10, 17), UPS, False),
        (date(2027, 12, 31), UPS, False),
        (date(2026, 10, 15), UNIUNI, True),
    ],
)
def test_dia_util_depende_da_transportadora(dia, transportadora, esperado):
    assert dia_util(dia, transportadora) is esperado


def test_contagem_de_dias_uteis_pula_feriado_e_fim_de_semana():
    assert somar_dias_uteis(date(2026, 11, 25), 2, UPS) == date(2026, 11, 30)
    assert dias_uteis_entre(date(2026, 10, 9), date(2026, 10, 16), USPS) == 4
    assert dias_uteis_entre(date(2026, 10, 9), date(2026, 10, 16), UNIUNI) == 5


def test_hoje_e_o_dia_em_nova_york():
    assert hoje_nos_eua(datetime(2026, 10, 17, 2, tzinfo=UTC)) == date(2026, 10, 16)


def test_relatorio_com_prazo_vencido():
    saida = calendario_eua("2026-10-09", 3, "USPS", AGORA)

    assert saida["hoje_eua"] == "16/10/2026 (sexta)"
    assert saida["dias_corridos_desde_inicio"] == 7
    assert saida["dias_uteis_desde_inicio"] == 4
    assert saida["contagem_comeca_em"] == "13/10/2026"
    assert saida["feriados_desde_inicio"][0]["feriado"] == "Columbus Day"
    assert saida["prazo"]["data_limite"] == "15/10/2026 (quinta)"
    assert saida["prazo"]["ja_venceu"] is True
    assert len(saida["prazo"]["feriados_no_prazo"]) == 1
    assert "feriados_ultimos_10_dias" not in saida


def test_prazo_em_aberto_da_ups_nao_conta_columbus_day():
    prazo = calendario_eua("2026-10-09", 6, "UPS", AGORA)["prazo"]

    assert (prazo["data_limite"], prazo["ja_venceu"]) == ("19/10/2026 (segunda)", False)
    assert prazo["feriados_no_prazo"] == []


def test_sem_inicio_mostra_os_feriados_por_perto():
    saida = calendario_eua(agora=AGORA)

    assert [f["feriado"] for f in saida["feriados_ultimos_10_dias"]] == ["Columbus Day"]
    assert saida["feriado_hoje"] is None
    assert "presumido" in saida["regra_da_transportadora"]
    assert "prazo" not in saida


def test_feriado_de_hoje_aparece():
    saida = calendario_eua(agora=datetime(2026, 11, 11, 15, tzinfo=UTC), transportadora="usps")

    assert saida["feriado_hoje"]["fecha"].startswith("só a USPS")
    assert saida["hoje_e_dia_util"] is False


@pytest.mark.parametrize("inicio", ["16/10/2026", "2026-02-30"])
def test_data_que_nao_serve_volta_com_erro(inicio):
    saida = calendario_eua(inicio, 3, "UPS", AGORA)

    assert saida["erro"] == "data_inicio inválida: use AAAA-MM-DD."
    assert "feriados_ultimos_10_dias" in saida and "prazo" not in saida


def test_data_de_amanha_tem_prazo_e_zero_dias_uteis():
    saida = calendario_eua("2026-10-17", 3, "UPS", AGORA)

    assert (saida["dias_corridos_desde_inicio"], saida["dias_uteis_desde_inicio"]) == (-1, 0)
    assert saida["prazo"]["data_limite"] == "21/10/2026 (quarta)"


def test_data_antiga_e_contada():
    assert calendario_eua("2024-10-14", agora=AGORA)["dias_corridos_desde_inicio"] == 732
    assert calendario_eua("0001-01-01", agora=AGORA)["dias_uteis_desde_inicio"] > 500_000


@pytest.mark.parametrize(("inicio", "dias"), [("2026-10-09", 0), ("2026-10-09", 61), (None, 3)])
def test_prazo_que_nao_serve_e_ignorado(inicio, dias):
    saida = calendario_eua(inicio, dias, "UPS", AGORA)

    assert saida == calendario_eua(inicio, None, "UPS", AGORA)
    assert "prazo" not in saida and "erro" not in saida
