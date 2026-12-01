from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from athena.api import auth
from athena.api.app import app
from athena.config import settings as modulo_settings
from athena.config.banco import get_engine
from athena.config.painel import ConfiguracaoInvalida
from athena.planilhas.acesso import CHAVE, ESCOPO, ler_selecao
from athena.planilhas.google import get_http
from tests.configuracao_falsa import EngineFalsa
from tests.planilhas_falsas import CAMPOS, Google

ROTA = "/v1/integracoes/planilhas"
SITE = "https://athena.exemplo.com"
UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30
CHEFE = "chefe@gexcorp.com.br"
TOKENS = {"access_token": "acesso", "refresh_token": "renova", "scope": ESCOPO}


@pytest.fixture
def google():
    return Google()


@pytest.fixture
def engine():
    return EngineFalsa()


@pytest.fixture
def cliente(google, engine, monkeypatch):
    for nome, valor in (CAMPOS | {"admins": CHEFE, "url_publica": f"{SITE}/"}).items():
        monkeypatch.setenv(f"ATHENA_{nome.upper()}", valor)
    modulo_settings.get_settings.cache_clear()
    app.dependency_overrides |= {get_engine: lambda: engine, get_http: lambda: google.http}
    cliente = TestClient(app, follow_redirects=False, base_url="https://testserver")
    entrar(cliente, CHEFE)
    yield cliente
    app.dependency_overrides.clear()
    modulo_settings.get_settings.cache_clear()


def entrar(cliente, email):
    sessao = auth.emitir_sessao(modulo_settings.get_settings(), email, "Pessoa")
    cliente.cookies.clear()
    cliente.cookies.set(auth.COOKIE_SESSAO, sessao)


def voltar(cliente, **parametros):
    consulta = parse_qs(urlparse(cliente.get(f"{ROTA}/iniciar").headers["location"]).query)
    parametros = {"code": "codigo", "state": consulta["state"][0]} | parametros
    return cliente.get(f"{ROTA}/callback", params=parametros)


def test_iniciar_manda_ao_google_com_a_url_de_retorno_exata(cliente):
    resposta = cliente.get(f"{ROTA}/iniciar")

    destino = urlparse(resposta.headers["location"])
    consulta = parse_qs(destino.query)
    assert (resposta.status_code, destino.netloc) == (302, "accounts.google.com")
    assert consulta["redirect_uri"] == [f"{SITE}{ROTA}/callback"]
    assert consulta["scope"] == [ESCOPO]
    assert (consulta["access_type"], consulta["prompt"]) == (["offline"], ["consent"])
    assert f"athena_planilhas_state={consulta['state'][0]}" in resposta.headers["set-cookie"]
    assert "HttpOnly" in resposta.headers["set-cookie"]


def test_volta_do_google_guarda_a_autorizacao(cliente, google, engine):
    google.token = (200, TOKENS)

    resposta = voltar(cliente)

    assert resposta.headers["location"] == f"{SITE}/?planilhas=ok"
    enviado = parse_qs(google.pedidos[0].content.decode())
    assert enviado["redirect_uri"] == [f"{SITE}{ROTA}/callback"]
    assert list(engine.valores) == [CHAVE]
    assert "renova" not in str(engine.valores)


@pytest.mark.parametrize(
    ("parametros", "resposta", "motivo"),
    [
        ({"error": "access_denied"}, None, "access_denied"),
        ({"error": "<script>"}, None, "error"),
        ({"code": ""}, None, "sem_codigo"),
        ({}, (400, {"error": "invalid_grant"}), "invalid_grant"),
        ({}, (500, []), "error"),
        ({}, (200, {"scope": ESCOPO}), "sem_token"),
    ],
)
def test_autorizacao_que_falha_diz_o_motivo_e_mantem_a_anterior(
    cliente, google, engine, parametros, resposta, motivo
):
    google.token = resposta
    engine.valores[CHAVE] = "anterior"

    destino = voltar(cliente, **parametros).headers["location"]

    assert destino == f"{SITE}/?planilhas=erro&motivo={motivo}"
    assert engine.valores == {CHAVE: "anterior"}


@pytest.mark.parametrize("falha", [ConfiguracaoInvalida("x"), OperationalError("x", {}, None)])
def test_falha_ao_gravar_volta_com_o_motivo_e_apaga_o_cookie(
    cliente, google, engine, monkeypatch, falha
):
    def cair():
        raise falha

    google.token = (200, TOKENS)
    monkeypatch.setattr(engine, "begin", cair)

    resposta = voltar(cliente)

    assert resposta.headers["location"] == f"{SITE}/?planilhas=erro&motivo=gravacao"
    assert 'athena_planilhas_state=""' in resposta.headers["set-cookie"]


def test_state_diferente_do_cookie_e_recusado(cliente, google):
    assert voltar(cliente, state="outro").status_code == 400
    assert voltar(cliente, state="").status_code == 400
    assert google.pedidos == []


@pytest.mark.parametrize("rota", ["iniciar", "callback"])
def test_so_admin_e_com_cliente_configurado(cliente, monkeypatch, rota):
    monkeypatch.delenv("ATHENA_PLANILHAS_CLIENT_ID")
    modulo_settings.get_settings.cache_clear()
    assert cliente.get(f"{ROTA}/{rota}").json()["code"] == "nao_configurada"
    entrar(cliente, "ana@gexcorp.com.br")
    assert cliente.get(f"{ROTA}/{rota}").status_code == 403
    cliente.cookies.clear()
    assert cliente.get(f"{ROTA}/{rota}").status_code == 401


def test_admin_escolhe_as_planilhas_conferidas_no_google(cliente, google, engine):
    google.token = (200, TOKENS)
    google.planilhas = {UMA: "Produtos", OUTRA: "Políticas"}
    voltar(cliente)

    resposta = cliente.put(ROTA, json={"planilhas": [UMA, OUTRA, UMA]})

    assert resposta.json() == {"planilhas": {UMA: "Produtos", OUTRA: "Políticas"}}
    assert ler_selecao(engine) == google.planilhas
    assert cliente.put(ROTA, json={"planilhas": []}).json() == {"planilhas": {}}
    assert ler_selecao(engine) == {}


def test_planilha_que_o_google_nega_nao_muda_a_escolha(cliente, google, engine):
    sem_conexao = cliente.put(ROTA, json={"planilhas": [UMA]})
    google.token = (200, TOKENS)
    google.planilhas = {UMA: "Produtos"}
    voltar(cliente)
    cliente.put(ROTA, json={"planilhas": [UMA]})

    negada = cliente.put(ROTA, json={"planilhas": [UMA, OUTRA]})

    assert (sem_conexao.status_code, negada.status_code) == (409, 409)
    assert "não está conectada" in sem_conexao.json()["error"]
    assert "Arquivo não encontrado" in negada.json()["error"]
    assert ler_selecao(engine) == {UMA: "Produtos"}


def test_escolha_so_de_admin_com_ate_5_ids_validos(cliente):
    assert cliente.put(ROTA, json={"planilhas": ["../curto"]}).status_code == 422
    assert cliente.put(ROTA, json={"planilhas": [UMA] * 6}).status_code == 422
    entrar(cliente, "ana@gexcorp.com.br")
    assert cliente.put(ROTA, json={"planilhas": []}).status_code == 403
    cliente.cookies.clear()
    assert cliente.put(ROTA, json={"planilhas": []}).status_code == 401


def test_planilha_sem_titulo_vira_falha_do_google(cliente, google, engine):
    google.token = (200, TOKENS)
    google.planilhas = {UMA: None}
    voltar(cliente)

    resposta = cliente.put(ROTA, json={"planilhas": [UMA]})

    assert (resposta.status_code, resposta.json()["code"]) == (409, "google_error")
