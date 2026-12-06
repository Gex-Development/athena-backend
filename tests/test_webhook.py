import asyncio
import json
import logging
import os
import time

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from starlette.requests import Request

from athena.api import webhooks
from athena.api.app import app
from athena.config.banco import get_engine
from athena.config.settings import Settings, get_settings
from athena.eventos import registro
from athena.eventos.registro import TipoEvento, listar, registrar
from athena.fila import enfileirar
from athena.sensor.catalogo import VERSAO_CATALOGO
from tests.test_entrada_chatwoot import SEGREDO, TEXTO, assinar, carga, troca_de_time

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
precisa_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
ROTA = "/v1/webhooks/chatwoot"
ENORME = b" " * (webhooks.MAIOR_CORPO + 1)
TOKEN = "t" * 40
CAMPOS = {
    "database_url": "postgresql://u:s@127.0.0.1:1/nada",
    "chatwoot_conta": 1,
    "chatwoot_webhook_secret": SEGREDO,
    "chatwoot_caixas": "62,63",
    "chatwoot_caixas_atendimento": "62",
}


@pytest.fixture
def cliente():
    app.dependency_overrides[get_settings] = lambda: Settings(**CAMPOS)
    app.dependency_overrides[get_engine] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def engine(cliente):
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.fila, athena.eventos"))
    app.dependency_overrides[get_engine] = lambda: motor
    yield motor
    motor.dispose()


def entregar(cliente, dados=None, corpo=None, instante=None, **cabecalhos):
    corpo = json.dumps(dados or carga()).encode() if corpo is None else corpo
    instante = str(int(time.time())) if instante is None else instante
    base = {
        "X-Chatwoot-Timestamp": instante,
        "X-Chatwoot-Signature": assinar(corpo, instante),
        "Content-Type": "application/json",
    }
    enviados = {nome: v for nome, v in (base | cabecalhos).items() if v is not None}
    return cliente.post(ROTA, content=corpo, headers=enviados)


def na_fila(engine):
    with engine.connect() as conexao:
        consulta = text("SELECT mensagem_id, conversa_id, caixa_id, estado FROM athena.fila")
        return [tuple(linha) for linha in conexao.execute(consulta)]


@precisa_banco
def test_mensagem_do_cliente_entra_na_fila_e_grava_o_recebida_uma_vez(cliente, engine):
    assert entregar(cliente).json() == {"status": "ok"}
    assert entregar(cliente).status_code == 200

    assert na_fila(engine) == [(900, 77, 62, "pendente")]
    eventos = listar(engine, conversa_id=77)
    assert [(e.tipo, e.dados["caixa"]) for e in eventos] == [(TipoEvento.RECEBIDA, 62)]
    assert eventos[0].versaoCatalogo == VERSAO_CATALOGO
    assert 0 <= eventos[0].duracaoMs < 5000


@precisa_banco
def test_texto_e_contato_nao_chegam_ao_banco_nem_ao_log(cliente, engine, caplog):
    with caplog.at_level(logging.DEBUG):
        entregar(cliente)

    with engine.connect() as conexao:
        guardado = str(
            conexao.execute(text("SELECT f.*, e.* FROM athena.fila f, athena.eventos e")).all()
        )
    for segredo in (TEXTO, "ana@exemplo.com", SEGREDO):
        assert segredo not in guardado
        assert segredo not in caplog.text


@precisa_banco
@pytest.mark.parametrize(
    "mudanca",
    [
        {"message_type": "outgoing"},
        {"private": True},
        {"sender": {"id": 1, "type": "agent_bot"}},
        {"account": {"id": 2}},
        {"inbox": {"id": 63}, "conversation": {"id": 77, "inbox_id": 63}},
        {"event": "message_updated"},
    ],
)
def test_o_resto_responde_200_sem_enfileirar(cliente, engine, mudanca):
    assert entregar(cliente, carga(**mudanca)).json() == {"status": "ok"}
    assert na_fila(engine) == []


def test_json_invalido_assinado_responde_200(cliente):
    assert entregar(cliente, corpo=b"{").json() == {"status": "ok"}


@pytest.mark.parametrize(
    "cabecalhos",
    [
        {"X-Chatwoot-Signature": "sha256=00"},
        {"X-Chatwoot-Signature": ""},
        {"X-Chatwoot-Signature": None},
        {"X-Chatwoot-Timestamp": ""},
        {"X-Chatwoot-Timestamp": None},
        {"X-Chatwoot-Timestamp": "1000"},
    ],
)
def test_sem_assinatura_valida_devolve_401(cliente, cabecalhos):
    resposta = entregar(cliente, **cabecalhos)

    assert resposta.status_code == 401
    assert resposta.json()["code"] == "unauthorized"


def test_instante_vencido_devolve_401_antes_de_ler_o_corpo(cliente):
    vencido = str(int(time.time()) - 301)

    assert entregar(cliente, instante=vencido, corpo=b"{}").status_code == 401
    assert entregar(cliente, instante=vencido, corpo=ENORME).status_code == 401


@pytest.mark.parametrize("segredo", [None, "", "  "])
def test_sem_segredo_configurado_recusa_toda_entrega(cliente, segredo):
    sem_segredo = CAMPOS | {"chatwoot_webhook_secret": segredo}
    app.dependency_overrides[get_settings] = lambda: Settings(**sem_segredo)
    instante = str(int(time.time()))
    assinatura = assinar(b"{}", instante, segredo or "")

    resposta = entregar(
        cliente, corpo=b"{}", instante=instante, **{"X-Chatwoot-Signature": assinatura}
    )

    assert resposta.status_code == 401


@pytest.mark.parametrize(
    ("configurado", "cabecalho", "status"),
    [
        (TOKEN, f"Bearer {TOKEN}", 200),
        (TOKEN, f"bearer {TOKEN}", 200),
        (TOKEN, f"Bearer {TOKEN}x", 401),
        (TOKEN, f"Basic {TOKEN}", 401),
        (TOKEN, "Bearer", 401),
        (TOKEN, "", 401),
        (None, f"Bearer {TOKEN}", 401),
        (None, "Bearer ", 401),
    ],
)
def test_token_interno_abre_a_rota_sem_assinatura_e_sem_ele_fica_fechada(
    cliente, configurado, cabecalho, status
):
    com_token = CAMPOS | {"webhook_token_interno": configurado}
    app.dependency_overrides[get_settings] = lambda: Settings(**com_token)
    cabecalhos = {"Authorization": cabecalho, "X-Chatwoot-Signature": None}

    resposta = entregar(cliente, corpo=b"{}", **cabecalhos)

    assert resposta.status_code == status
    assert entregar(cliente, corpo=b"{}").status_code == 200


def test_espacos_em_volta_do_segredo_sao_ignorados(cliente):
    com_espacos = CAMPOS | {"chatwoot_webhook_secret": f" {SEGREDO}\n"}
    app.dependency_overrides[get_settings] = lambda: Settings(**com_espacos)

    assert entregar(cliente, corpo=b"{}").status_code == 200
    assert entregar(cliente, **{"X-Chatwoot-Signature": "sha256=00"}).status_code == 401


def test_json_so_e_lido_depois_da_assinatura(cliente, monkeypatch):
    lidos = []
    monkeypatch.setattr(webhooks, "aceitar", lambda *args: lidos.append(args))

    entregar(cliente, **{"X-Chatwoot-Signature": "sha256=00"})
    assert lidos == []
    entregar(cliente)
    assert len(lidos) == 1


def test_corpo_cortado_pela_queda_da_conexao_e_recusado():
    partes = iter([{"type": "http.request", "body": b"{", "more_body": True}])

    async def receive():
        return next(partes, {"type": "http.disconnect"})

    instante = str(int(time.time())).encode()
    cabecalhos = [(b"x-chatwoot-timestamp", instante)]
    pedido = Request({"type": "http", "method": "POST", "headers": cabecalhos}, receive)

    with pytest.raises(HTTPException) as recusa:
        asyncio.run(webhooks.corpo_assinado(pedido, SEGREDO))

    assert recusa.value.status_code == 401


def test_corpo_maior_que_o_teto_devolve_413(cliente):
    no_teto = entregar(cliente, corpo=b" " * webhooks.MAIOR_CORPO)
    acima = entregar(cliente, corpo=ENORME, **{"X-Chatwoot-Signature": "sha256=00"})

    assert no_teto.status_code == 200
    assert (acima.status_code, acima.json()["code"]) == (413, "payload_too_large")


@precisa_banco
def test_item_e_recebida_entram_juntos_ou_o_reenvio_repete_os_dois(cliente, engine, monkeypatch):
    def falhar(*_, **__):
        raise OperationalError("INSERT", {}, Exception("fora"))

    with monkeypatch.context() as troca:
        troca.setattr(webhooks, "registrar", falhar)
        with pytest.raises(OperationalError):
            entregar(cliente)
    assert na_fila(engine) == []

    assert entregar(cliente).status_code == 200
    assert len(na_fila(engine)) == 1
    assert [e.tipo for e in listar(engine)] == [TipoEvento.RECEBIDA]


@precisa_banco
def test_ninguem_ve_o_item_antes_do_recebida(cliente, engine, monkeypatch):
    vistos = []

    def registrar(*args, **campos):
        vistos.append((na_fila(engine), args[0].in_transaction()))
        return registro.registrar(*args, **campos)

    monkeypatch.setattr(webhooks, "registrar", registrar)
    entregar(cliente)

    assert vistos == [([], True)]


def test_fila_fora_do_ar_devolve_erro_para_o_chatwoot(cliente):
    prazo = {"connect_timeout": 1}
    fora = create_engine("postgresql+psycopg://u:s@127.0.0.1:1/nada", connect_args=prazo)
    app.dependency_overrides[get_engine] = lambda: fora

    assert entregar(TestClient(app, raise_server_exceptions=False)).status_code == 500


EXECUTANDO = "estado = 'executando', posse = gen_random_uuid(), posse_ate = now()"
JA_ATENDIDA = (
    "TRUNCATE athena.chatwoot_gravacoes, athena.chatwoot_notas",
    "UPDATE athena.fila SET estado = 'concluida', tentativas = 2, nota_em = now()",
    "INSERT INTO athena.chatwoot_notas VALUES (77, 900, repeat('a', 64), 5)",
)


def classificada(engine):
    with engine.begin() as conexao:
        fila = enfileirar(conexao, mensagem_id=900, conversa_id=77, caixa_id=62)
        for comando in JA_ATENDIDA:
            conexao.execute(text(comando))
        registrar(conexao, 77, TipoEvento.CLASSIFICADA, dados={"fila": fila})
    return fila


def pedidos_de_reclassificacao(engine):
    return [e.dados for e in listar(engine) if e.dados.get("acao") == "reclassificar"]


@precisa_banco
def test_troca_de_time_reabre_a_ultima_mensagem_da_conversa_classificada(cliente, engine):
    fila = classificada(engine)

    assert entregar(cliente, troca_de_time()).json() == {"status": "ok"}

    assert na_fila(engine) == [(900, 77, 62, "pendente")]
    pedido = {"passo": "entrada", "acao": "reclassificar", "fila": fila, "time": 2}
    assert pedidos_de_reclassificacao(engine) == [pedido]
    with engine.connect() as conexao:
        limpa = text("SELECT tentativas, nota_em FROM athena.fila")
        assert conexao.execute(limpa).one() == (0, None)
        assert conexao.execute(text("SELECT count(*) FROM athena.chatwoot_notas")).scalar() == 1


@precisa_banco
@pytest.mark.parametrize(
    "preparo",
    [
        "DELETE FROM athena.eventos",
        "WITH t AS (INSERT INTO athena.eventos (conversa_id, tipo, dados) "
        "VALUES (77, 'passo', jsonb_build_object('acao', 'tentou_time', 'time', 2))) "
        "INSERT INTO athena.chatwoot_gravacoes (conversa_id, times) VALUES (77, '[1, 2]')",
        "INSERT INTO athena.chatwoot_gravacoes (conversa_id, times, alterado_em) "
        "VALUES (77, '[2]', now() - interval '1 day')",
    ],
)
def test_troca_sem_classificacao_ou_feita_pela_athena_nao_reabre(cliente, engine, preparo):
    classificada(engine)
    with engine.begin() as conexao:
        conexao.execute(text(preparo))

    assert entregar(cliente, troca_de_time()).status_code == 200

    assert na_fila(engine)[0][3] != "pendente"
    assert pedidos_de_reclassificacao(engine) == []


@precisa_banco
def test_troca_para_o_time_nao_confirmado_reabre_depois_do_prazo(cliente, engine):
    classificada(engine)
    with engine.begin() as conexao:
        conexao.execute(
            text(
                "WITH t AS (INSERT INTO athena.eventos (conversa_id, tipo, dados, em_utc) "
                "VALUES (77, 'passo', jsonb_build_object('acao', 'tentou_time', 'time', 2), "
                "now() - interval '1 day')) "
                "INSERT INTO athena.chatwoot_gravacoes (conversa_id, times) VALUES (77, '[1, 2]')"
            )
        )

    assert entregar(cliente, troca_de_time()).status_code == 200

    assert na_fila(engine)[0][3] == "pendente"


@precisa_banco
def test_troca_durante_a_execucao_fica_pedida_sem_reabrir(cliente, engine):
    fila = classificada(engine)
    with engine.begin() as conexao:
        conexao.execute(text(f"UPDATE athena.fila SET {EXECUTANDO}"))

    entregar(cliente, troca_de_time())

    assert na_fila(engine)[0][3] == "executando"
    assert pedidos_de_reclassificacao(engine) == [
        {"passo": "entrada", "acao": "reclassificar", "fila": fila, "time": 2}
    ]


@precisa_banco
def test_entrega_repetida_da_troca_reabre_uma_vez(cliente, engine):
    classificada(engine)
    entregar(cliente, troca_de_time())
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET estado = 'concluida'"))

    entregar(cliente, troca_de_time())

    assert na_fila(engine)[0][3] == "concluida"
    assert len(pedidos_de_reclassificacao(engine)) == 1


@precisa_banco
def test_volta_para_o_time_que_a_athena_gravou_reabre(cliente, engine):
    classificada(engine)
    gravado = "INSERT INTO athena.chatwoot_gravacoes (conversa_id, times) VALUES (77, '[1]')"
    with engine.begin() as conexao:
        conexao.execute(text(gravado))
    entregar(cliente, troca_de_time())
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET estado = 'concluida'"))
    volta = [{"team_id": {"previous_value": 2, "current_value": 1}}]

    entregar(cliente, troca_de_time(changed_attributes=volta))

    assert na_fila(engine)[0][3] == "pendente"
    assert [p["time"] for p in pedidos_de_reclassificacao(engine)] == [1, 2]
