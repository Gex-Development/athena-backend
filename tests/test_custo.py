from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from athena.config.settings import Settings
from athena.eventos import custo
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento, registrar
from tests import test_eventos

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
CONFIG = SimpleNamespace(teto_contato_usd=Decimal("0.50"))


@pytest.fixture(autouse=True)
def dia(monkeypatch):
    inicio = custo.inicio_do_dia_utc()
    monkeypatch.setattr(custo, "inicio_do_dia_utc", lambda: inicio)
    return inicio


def gastar(engine, *valores, contato=12):
    medicao = Medicao(passo=Passo.CHAT, versao_catalogo="v1", conversa_id=1, contato_id=contato)
    for valor in valores:
        medicao.somar_ia(valor, "typesafe/jev")
    gravar_medicao(engine, medicao)


def test_teto_padrao_e_meio_dolar_e_aceita_qualquer_valor_positivo(monkeypatch):
    base = {"database_url": "postgresql://u:s@h/db"}
    monkeypatch.delenv("ATHENA_TETO_CONTATO_USD", raising=False)

    assert Settings(**base, _env_file=None).teto_contato_usd == Decimal("0.50")
    monkeypatch.setenv("ATHENA_TETO_CONTATO_USD", "0.05")
    assert Settings(**base).teto_contato_usd == Decimal("0.05")


@pytest.mark.parametrize("teto", ["0", "-1", "NaN", "Infinity", "meio"])
def test_teto_sem_valor_util_e_recusado(teto):
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql://u:s@h/db", teto_contato_usd=teto)


@precisa_banco
def test_teto_estoura_ao_alcancar_o_valor_so_para_aquele_contato(engine):
    gastar(engine, 0.4)
    gastar(engine, 9, contato=1)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, 0.1)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize("valor", [None, float("nan"), -1.0])
def test_chamada_sem_custo_conta_pelo_estimado_e_o_teto_fecha(engine, valor):
    gastar(engine, *[valor] * 30)
    gastar(engine, *[valor] * 9, 0.1)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, valor)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_gasto_de_passo_que_falhou_ou_sem_conversa_conta_no_teto(engine):
    medicao = Medicao(passo=Passo.CHAT, versao_catalogo="v1", conversa_id=None, contato_id=12)
    with pytest.raises(KeyError), medicao:
        medicao.somar_ia(0.5, "typesafe/jev")
        raise KeyError
    gravar_medicao(engine, medicao)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_custo_gravado_sem_contato_nao_conta_para_ninguem(engine):
    gastar(engine, 9, contato=None)

    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_dez_chamadas_de_cinco_centavos_alcancam_meio_dolar(engine):
    gastar(engine, *[0.05] * 10)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize("ruim", ["caro", None, True, -9, [5], {}])
def test_custo_gravado_ilegivel_conta_como_chamada_sem_custo(engine, ruim):
    registrar(engine, 1, TipoEvento.PASSO, dados={"custoUsd": ruim, "contato": 12})
    registrar(engine, 1, TipoEvento.PASSO, dados={"semCusto": "x", "contato": 12})
    gastar(engine, 0.48)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, 0.01)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize(("segundos", "estourou"), [(-1, False), (0, True)])
def test_gasto_do_dia_comeca_a_meia_noite(engine, dia, segundos, estourou):
    gastar(engine, 9)
    with engine.begin() as conexao:
        conexao.execute(
            text("UPDATE athena.eventos SET em_utc = :em"),
            {"em": dia + timedelta(seconds=segundos)},
        )

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12) is estourou
