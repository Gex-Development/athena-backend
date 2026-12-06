import dataclasses
import os
import threading
import time
from functools import partial
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from athena import fila
from athena.eventos.registro import TipoEvento, listar, registrar
from athena.fila import concluir, enfileirar, reivindicar

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
CAIXAS = frozenset({62})
PARAMETROS = {"caixas": [62], "posse": 360, "janela": 0}
ESPERANDO = text(
    "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
    "WHERE a.datname = current_database() AND l.locktype = 'transactionid' AND NOT l.granted"
)


def configuracao() -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    return config


@pytest.fixture
def engine():
    command.upgrade(configuracao(), "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.fila"))
    yield motor
    motor.dispose()


def por(engine, mensagem, conversa=7, caixa=62):
    with engine.begin() as conexao:
        return enfileirar(conexao, mensagem_id=mensagem, conversa_id=conversa, caixa_id=caixa)


def estados(engine):
    with engine.connect() as conexao:
        return list(conexao.execute(text("SELECT estado FROM athena.fila ORDER BY id")).scalars())


def test_mensagem_repetida_entra_uma_vez(engine):
    assert por(engine, 100) is not None
    assert por(engine, 100) is None
    assert estados(engine) == ["pendente"]


def test_fila_nao_tem_coluna_de_texto_do_cliente_nem_de_contato(engine):
    colunas = inspect(engine).get_columns("fila", schema="athena")

    de_texto = {
        c["name"] for c in colunas if str(c["type"]).startswith(("TEXT", "VARCHAR", "JSON"))
    }
    assert de_texto == {"estado", "falha_passo", "falha_erro"}


def test_item_reivindicado_traz_os_ids_e_conta_a_tentativa(engine):
    numero = por(engine, 100)

    item = reivindicar(engine, CAIXAS)

    assert (item.id, item.mensagem_id, item.conversa_id, item.caixa_id) == (numero, 100, 7, 62)
    assert item.tentativas == 1
    with engine.connect() as conexao:
        prazo = text("SELECT posse_ate - alterado_em = interval '360 seconds' FROM athena.fila")
        assert conexao.execute(prazo).scalar_one()
    assert reivindicar(engine, CAIXAS) is None


def test_uma_conversa_por_vez_e_outras_conversas_seguem(engine):
    por(engine, 100)
    por(engine, 101)
    por(engine, 102, conversa=8)

    primeiro, outro = reivindicar(engine, CAIXAS), reivindicar(engine, CAIXAS)

    assert (primeiro.mensagem_id, outro.mensagem_id) == (100, 102)
    assert reivindicar(engine, CAIXAS) is None
    assert concluir(engine, primeiro)
    assert reivindicar(engine, CAIXAS).mensagem_id == 101


def test_mensagem_velha_que_chega_tarde_espera_sem_travar_as_outras_conversas(engine):
    por(engine, 101)
    nova = reivindicar(engine, CAIXAS)
    por(engine, 100)
    por(engine, 102, conversa=8)

    assert reivindicar(engine, CAIXAS).mensagem_id == 102
    assert concluir(engine, nova)
    assert reivindicar(engine, CAIXAS).mensagem_id == 100


def test_corrida_na_mesma_conversa_perde_sem_erro(engine):
    por(engine, 101)
    achados = []
    with engine.connect() as dona, engine.connect() as olheira:
        enfileirar(dona, mensagem_id=100, conversa_id=7, caixa_id=62)
        dona.execute(fila.REIVINDICAR, PARAMETROS)
        rival = threading.Thread(target=lambda: achados.append(reivindicar(engine, CAIXAS)))
        rival.start()
        esperando = 0
        for _ in range(100):
            esperando = olheira.execute(ESPERANDO).scalar_one()
            olheira.rollback()
            if esperando:
                break
            time.sleep(0.05)
        dona.commit()
        rival.join(timeout=20)

    assert (esperando, achados) == (1, [None])
    assert estados(engine) == ["pendente", "executando"]


def test_dois_workers_ao_mesmo_tempo_pegam_itens_diferentes(engine):
    por(engine, 100)
    por(engine, 101, conversa=8)
    rival = create_engine(URL_TESTE, connect_args={"options": "-c lock_timeout=5000"})
    with engine.connect() as dona:
        pego = dona.execute(fila.REIVINDICAR, PARAMETROS).mappings().one()
        outro = reivindicar(rival, CAIXAS)
        dona.commit()
    rival.dispose()

    assert (pego["mensagem_id"], outro.mensagem_id) == (100, 101)


@pytest.mark.parametrize("caixas", [frozenset(), frozenset({63})])
def test_caixa_fora_da_lista_nao_e_pega(engine, caixas):
    por(engine, 100)

    assert reivindicar(engine, caixas) is None
    assert estados(engine) == ["pendente"]


@pytest.mark.parametrize("caixas", ["62", {"62"}, [5.9], [True], [None]])
def test_caixa_que_nao_e_inteiro_da_erro_e_nao_vira_outra_caixa(engine, caixas):
    por(engine, 100, caixa=6)

    with pytest.raises(TypeError):
        reivindicar(engine, caixas)
    assert estados(engine) == ["pendente"]


def test_item_com_espera_fica_para_depois(engine):
    por(engine, 100)
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET disponivel_em = now() + interval '1 minute'"))

    assert reivindicar(engine, CAIXAS) is None


def test_mensagens_seguidas_da_conversa_sao_atendidas_uma_vez_pela_ultima(engine):
    with engine.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.eventos"))
    primeira, segunda, ultima = por(engine, 100), por(engine, 101), por(engine, 102)
    por(engine, 200, conversa=8)
    assert reivindicar(engine, CAIXAS, 10) is None
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET criado_em = now() - interval '11 seconds'"))
    tardia = por(engine, 103)

    item = reivindicar(engine, CAIXAS, 10)
    outra = reivindicar(engine, CAIXAS, 10)

    assert (item.id, item.mensagem_id, item.agrupadas) == (ultima, 102, (primeira, segunda))
    assert item.mensagens_agrupadas == (100, 101)
    assert (outra.mensagem_id, outra.agrupadas) == (200, ())
    assert reivindicar(engine, CAIXAS, 10) is None
    assert estados(engine) == ["concluida", "concluida", "executando", "executando", "pendente"]
    eventos = [(e.tipo.value, e.dados) for e in reversed(listar(engine, conversa_id=7))]
    assert eventos == [
        ("passo", {"passo": "entrada", "acao": "agrupada", "fila": numero, "atendidaPela": ultima})
        for numero in (primeira, segunda)
    ]
    assert fila.devolver(engine, item, "fluxo", "Erro") == "pendente"
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET disponivel_em = now()"))
    de_novo = reivindicar(engine, CAIXAS, 10)
    assert (de_novo.id, de_novo.agrupadas, de_novo.mensagens_agrupadas) == (ultima, (), (100, 101))
    assert concluir(engine, de_novo)
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET criado_em = now() - interval '11 seconds'"))
    assert reivindicar(engine, CAIXAS, 10).id == tardia


def test_mensagem_no_debounce_ou_em_espera_nao_e_atendida_antes_da_hora(engine):
    primeira, segunda = por(engine, 100), por(engine, 101)
    mudar = text(
        "UPDATE athena.fila SET criado_em = now() - make_interval(secs => :idade), "
        "disponivel_em = now() + make_interval(secs => :espera) WHERE id = :id"
    )
    with engine.begin() as conexao:
        conexao.execute(mudar, {"id": primeira, "idade": 11, "espera": 0})
        conexao.execute(mudar, {"id": segunda, "idade": 5, "espera": 0})

    assert reivindicar(engine, CAIXAS, 10) is None

    with engine.begin() as conexao:
        conexao.execute(mudar, {"id": segunda, "idade": 11, "espera": 60})
    item = reivindicar(engine, CAIXAS, 10)

    assert (item.id, item.agrupadas) == (primeira, ())
    assert estados(engine) == ["executando", "pendente"]


def test_troca_de_time_pedida_durante_a_execucao_reabre_ao_concluir(engine):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)
    pedido = {"passo": "entrada", "acao": "reclassificar", "fila": item.id, "time": 2}
    with engine.begin() as conexao:
        registrar(conexao, 7, TipoEvento.PASSO, dados=pedido)

    assert concluir(engine, item)
    assert estados(engine) == ["pendente"]


def pedir_troca(engine, item):
    pedido = {"passo": "entrada", "acao": "reclassificar", "fila": item.id, "time": 2}
    with engine.begin() as conexao:
        registrar(conexao, 7, TipoEvento.PASSO, dados=pedido)


@pytest.mark.parametrize(("definitiva", "fica"), [(False, "pendente"), (True, "morta")])
def test_devolver_com_troca_pedida_reabre_so_se_nao_for_definitiva(engine, definitiva, fica):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)
    pedir_troca(engine, item)

    assert fila.devolver(engine, item, "passo", "erro", definitiva=definitiva) == fica
    assert estados(engine) == [fica]


def test_vencida_com_troca_pedida_volta_pendente_e_nao_morre(engine):
    por(engine, 100)
    pedir_troca(engine, reivindicar(engine, CAIXAS))
    vencer = "UPDATE athena.fila SET tentativas = 4, posse_ate = now() - interval '1 second'"
    with engine.begin() as conexao:
        conexao.execute(text(vencer))

    assert fila.recuperar_vencidas(engine, "passo", "erro") == []
    assert estados(engine) == ["pendente"]


def test_troca_pedida_enquanto_a_vencida_e_recuperada_nao_se_perde(engine):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)
    vencer = "UPDATE athena.fila SET tentativas = 4, posse_ate = now() - interval '1 second'"
    with engine.begin() as conexao:
        conexao.execute(text(vencer))
    achados = []
    with engine.connect() as webhook, engine.connect() as olheira:
        webhook.execute(text("SELECT id FROM athena.fila FOR UPDATE"))
        pedido = {"passo": "entrada", "acao": "reclassificar", "fila": item.id, "time": 2}
        registrar(webhook, 7, TipoEvento.PASSO, dados=pedido)
        recuperar = partial(fila.recuperar_vencidas, engine, "passo", "erro")
        rival = threading.Thread(target=lambda: achados.append(recuperar()))
        rival.start()
        esperando = 0
        for _ in range(100):
            esperando = olheira.execute(ESPERANDO).scalar_one()
            olheira.rollback()
            if esperando:
                break
            time.sleep(0.05)
        webhook.commit()
        rival.join(timeout=20)

    assert (esperando, achados) == (1, [[]])
    assert estados(engine) == ["pendente"]


def test_posse_de_outro_nao_conclui(engine):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)

    assert not concluir(engine, dataclasses.replace(item, posse=uuid4()))
    assert estados(engine) == ["executando"]
    assert concluir(engine, item)
    assert not concluir(engine, item)
    assert estados(engine) == ["concluida"]


@pytest.mark.parametrize(
    ("mudanca", "regra"),
    [
        ("estado = 'executando'", "fila_posse_so_executando"),
        ("estado = 'executando', posse_ate = now()", "fila_posse_so_executando"),
        ("estado = 'executando', posse = gen_random_uuid()", "fila_posse_so_executando"),
        ("posse = gen_random_uuid(), posse_ate = now()", "fila_posse_so_executando"),
        ("posse_ate = now()", "fila_posse_so_executando"),
        ("estado = 'outro'", "fila_estado_valido"),
        ("mensagem_id = 0", "fila_ids_positivos"),
        ("conversa_id = -1", "fila_ids_positivos"),
        ("caixa_id = 0", "fila_ids_positivos"),
        ("estado='executando', posse=gen_random_uuid(), posse_ate=now()", "fila_uma_por_conversa"),
    ],
)
def test_banco_recusa_item_invalido(engine, mudanca, regra):
    por(engine, 100)
    por(engine, 101)
    with pytest.raises(IntegrityError, match=regra), engine.begin() as conexao:
        conexao.execute(text(f"UPDATE athena.fila SET {mudanca}"))


def test_erro_do_banco_que_nao_e_corrida_aparece(engine, monkeypatch):
    por(engine, 100)
    monkeypatch.setattr(fila, "POSSE_SEGUNDOS", None)

    with pytest.raises(IntegrityError):
        reivindicar(engine, CAIXAS)
    assert estados(engine) == ["pendente"]


def test_migration_desce_e_sobe(engine):
    revisoes = ScriptDirectory.from_config(configuracao()).walk_revisions()
    da_fila = next(r for r in revisoes if r.path.endswith("_fila.py"))
    command.downgrade(configuracao(), da_fila.down_revision)
    assert "fila" not in inspect(engine).get_table_names(schema="athena")

    command.upgrade(configuracao(), "head")
    assert "fila" in inspect(engine).get_table_names(schema="athena")
