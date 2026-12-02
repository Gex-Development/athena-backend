import os
import runpy
import threading
from types import SimpleNamespace

import httpx
import pytest
from agno.db.in_memory import InMemoryDb
from agno.os import AgentOS
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text

from athena.api import app as modulo_app
from athena.config.settings import Settings
from athena.eventos import alertas, custo, registro, rotina
from athena.eventos.registro import TipoEvento, listar, registrar
from tests import test_alertas, test_eventos

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
precisa_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
banco_limpo, banco = test_eventos.engine, test_alertas.engine
CONFIG = SimpleNamespace(eventos_retencao_dias=30, openrouter_api_key=None)


def semear(engine, *idades):
    comando = text("UPDATE athena.eventos SET em_utc = now() - conversa_id * interval '1 day'")
    for idade in idades:
        registrar(engine, idade, TipoEvento.RECEBIDA)
    with engine.begin() as conexao:
        conexao.execute(comando)


@pytest.fixture
def engine():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.eventos"))
        conexao.execute(text("DELETE FROM athena.configuracao WHERE chave LIKE 'eventos.%'"))
    yield motor
    motor.dispose()


@pytest.mark.parametrize("dias", ["0", "-1", "29", "3651", "30.5", "nan", "trinta"])
def test_retencao_fora_do_limite_e_recusada(monkeypatch, dias):
    monkeypatch.setenv("ATHENA_EVENTOS_RETENCAO_DIAS", dias)

    with pytest.raises(ValidationError, match="eventos_retencao_dias"):
        Settings()


def test_valores_do_contrato(monkeypatch):
    monkeypatch.delenv("ATHENA_EVENTOS_RETENCAO_DIAS", raising=False)
    assert Settings(_env_file=None).eventos_retencao_dias == 180
    for dias in (30, 3650):
        monkeypatch.setenv("ATHENA_EVENTOS_RETENCAO_DIAS", str(dias))
        assert Settings().eventos_retencao_dias == dias
    assert (registro.LOTE, rotina.INTERVALO, rotina.ESPERA_PARADA) == (5000, 300, 5)


@precisa_banco
def test_tique_apaga_os_antigos_em_lotes_e_guarda_os_novos(engine, monkeypatch, caplog):
    monkeypatch.setattr(registro, "LOTE", 2)
    semear(engine, 33, 35, 29, 31, 34, 32)
    caplog.set_level("INFO", logger="athena")
    feitos = []
    event.listen(engine, "after_cursor_execute", lambda _, c, *a: feitos.append(c.statusmessage))

    assert rotina.tique(engine, CONFIG, fora_da_trava=()) is True
    assert rotina.tique(engine, CONFIG, fora_da_trava=()) is True

    assert [e.conversaId for e in listar(engine)] == [29]
    assert [f[-1] for f in feitos if f.startswith("DELETE")] == ["2", "2", "1", "0"]
    assert caplog.messages == ["Expurgo apagou 5 eventos"]


@precisa_banco
def test_tique_padrao_expurga_e_grava_a_fatura_sem_prender_o_banco_na_consulta(banco, monkeypatch):
    semear(banco, 181)
    registrar(banco, 1, TipoEvento.PASSO, dados={"custoUsd": 0.5})
    registrar(banco, 1, TipoEvento.FALHOU, dados={"erro": "ErroZDR", "grave": True})
    presos = []

    def responder(pedido):
        presos.append(banco.pool.checkedout())
        assert pedido.headers["Authorization"] == "Bearer chave-inventada"
        return httpx.Response(200, json={"data": {"usage_daily": 0.52}})

    cliente = httpx.Client(transport=httpx.MockTransport(responder))
    monkeypatch.setattr(httpx, "Client", lambda: cliente)
    monkeypatch.setattr(alertas, "entregar", lambda *_: presos.append(banco.pool.checkedout()))
    config = test_alertas.configuracao(openrouter_api_key="chave-inventada")

    assert rotina.tique(banco, config) is True

    assert presos == [0, 0]
    assert [e.conversaId for e in listar(banco)] == [1, 1]
    (conferida,) = custo.listar_conferencias(banco).values()
    assert (conferida.registradoUsd, conferida.openrouterUsd, conferida.bate) == (0.5, 0.52, True)


@precisa_banco
def test_lote_que_falha_nao_desfaz_os_anteriores(engine, monkeypatch):
    monkeypatch.setattr(registro, "LOTE", 2)
    semear(engine, 33, 35, 31, 34, 32)
    quedas = iter([False, True])

    def cair_no_segundo(_conexao, _cursor, sql, *_):
        if sql.startswith("DELETE") and next(quedas, False):
            raise RuntimeError("banco fora")

    event.listen(engine, "before_cursor_execute", cair_no_segundo)

    assert rotina.tique(engine, CONFIG) is True
    assert sorted(e.conversaId for e in listar(engine)) == [31, 32, 33]
    assert rotina.tique(engine, CONFIG) is True
    assert listar(engine) == []


@precisa_banco
def test_outra_replica_com_a_trava_nao_roda_de_novo(engine):
    rodadas = []

    def outra_replica():
        return rotina.tique(engine, CONFIG, [lambda *_: rodadas.append("dupla")])

    with engine.begin() as dona:
        dona.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:trava))"), {"trava": rotina.TRAVA}
        )
        assert outra_replica() is False

    assert rodadas == []
    assert rotina.tique(engine, CONFIG, [lambda *_: rodadas.append(outra_replica())]) is True
    assert rodadas == [False]
    presas = text(
        "SELECT 1 FROM pg_locks JOIN pg_database ON database = pg_database.oid "
        "WHERE locktype = 'advisory' AND datname = current_database()"
    )
    with engine.connect() as conexao:
        assert conexao.execute(presas).all() == []


@precisa_banco
def test_tarefa_com_erro_nao_impede_a_seguinte_nem_vaza(engine, caplog):
    rodadas = []

    def quebrar(*_):
        raise RuntimeError("frase-inventada-do-cliente")

    assert rotina.tique(engine, CONFIG, [quebrar, lambda *_: rodadas.append(1)]) is True

    assert rodadas == [1]
    assert "Rotina quebrar falhou (RuntimeError)" in caplog.text
    assert "frase-inventada" not in caplog.text


def preparar_laco(monkeypatch, ao_rodar, producao=True):
    monkeypatch.setattr(rotina, "get_settings", lambda: SimpleNamespace(producao=producao))
    monkeypatch.setattr(rotina, "get_engine", lambda: "banco")
    monkeypatch.setattr(rotina, "tique", ao_rodar)


def fios():
    return [f for f in threading.enumerate() if f.name == "athena-rotina"]


def test_em_producao_roda_ja_na_subida_sobrevive_a_erro_e_para_na_descida(monkeypatch, caplog):
    rodou_de_novo = threading.Event()
    rodadas = []

    def falhar_uma_vez(engine, settings):
        rodadas.append((engine, settings.producao))
        if len(rodadas) == 1:
            raise RuntimeError("frase-inventada-do-banco")
        rodou_de_novo.set()

    preparar_laco(monkeypatch, falhar_uma_vez)
    monkeypatch.setattr(rotina, "INTERVALO", 0.01)
    with TestClient(FastAPI(lifespan=rotina.vida)):
        assert rodou_de_novo.wait(5)

    assert fios() == []
    assert set(rodadas) == {("banco", True)}
    falhas = [(r.getMessage(), r.exc_info) for r in caplog.records if r.name == "athena.rotina"]
    assert falhas == [("Rotina não rodou (RuntimeError)", None)]
    assert "frase-inventada" not in caplog.text


@pytest.mark.parametrize("espera", [5, 0.05])
def test_descida_espera_a_rodada_em_andamento_so_ate_o_limite(monkeypatch, espera):
    comecou, soltar = threading.Event(), threading.Event()
    preparar_laco(monkeypatch, lambda *_: comecou.set() or soltar.wait(1))
    monkeypatch.setattr(rotina, "ESPERA_PARADA", espera)
    with TestClient(FastAPI(lifespan=rotina.vida)):
        assert comecou.wait(5)
    presos = fios()
    soltar.set()
    for fio in presos:
        fio.join(5)

    assert len(presos) == (espera < 1)
    assert fios() == []


def test_fora_de_producao_a_rotina_nao_sobe(monkeypatch):
    rodadas = []
    preparar_laco(monkeypatch, lambda *_: rodadas.append(1), producao=False)

    with TestClient(FastAPI(lifespan=rotina.vida)):
        assert (fios(), rodadas) == ([], [])


def test_app_da_athena_dentro_do_agent_os_liga_a_rotina(monkeypatch):
    rodou = threading.Event()
    preparar_laco(monkeypatch, lambda *_: rodou.set())
    base = runpy.run_path(modulo_app.__file__)["app"]
    app = AgentOS(id="teste", db=InMemoryDb(), base_app=base, telemetry=False).get_app()

    with TestClient(app):
        assert rodou.wait(5)
    assert fios() == []
