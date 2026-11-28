import re

import pytest
from fastapi.testclient import TestClient

from athena.api import auth
from athena.api.app import app
from athena.config import settings as modulo_settings
from tests.test_contrato import operacoes_do_contrato

PUBLICAS = {
    ("GET", "/health"),
    ("GET", "/auth/google/start"),
    ("GET", "/auth/google/callback"),
    ("POST", "/auth/magic-link"),
    ("GET", "/auth/magic-link/entrar"),
    ("POST", "/webhooks/chatwoot"),
}
NO_AR = {
    chave: operacao
    for chave, operacao in operacoes_do_contrato().items()
    if operacao.get("x-implementada") is True
}
COM_LOGIN = sorted(set(NO_AR) - PUBLICAS - {("POST", "/auth/logout")})
SO_ADMIN = sorted(chave for chave in COM_LOGIN if NO_AR[chave].get("x-papel") == "admin")


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setenv("ATHENA_ADMINS", "chefe@gexcorp.com.br")
    modulo_settings.get_settings.cache_clear()
    yield TestClient(app)
    modulo_settings.get_settings.cache_clear()


def entrar(cliente, email):
    sessao = auth.emitir_sessao(modulo_settings.get_settings(), email, "Maria Souza")
    cliente.cookies.set(auth.COOKIE_SESSAO, sessao)


def chamar(cliente, metodo, caminho):
    return cliente.request(metodo, "/v1" + re.sub(r"\{\w+\}", "1", caminho))


def test_o_contrato_tem_rota_de_admin_e_rota_de_todos():
    assert ("GET", "/agente/eventos") in SO_ADMIN
    assert ("GET", "/me") in set(COM_LOGIN) - set(SO_ADMIN)


@pytest.mark.parametrize(("metodo", "caminho"), COM_LOGIN)
def test_rota_protegida_sem_login_devolve_401(cliente, metodo, caminho):
    resposta = chamar(cliente, metodo, caminho)

    assert resposta.status_code == 401
    assert resposta.json()["code"] == "unauthorized"


@pytest.mark.parametrize(("metodo", "caminho"), SO_ADMIN)
def test_analista_em_rota_de_admin_recebe_403(cliente, metodo, caminho):
    entrar(cliente, "maria@gexcorp.com.br")

    resposta = chamar(cliente, metodo, caminho)

    assert resposta.status_code == 403
    assert resposta.json()["code"] == "forbidden"


def test_quem_sai_da_lista_de_admins_perde_o_papel_sem_novo_login(cliente, monkeypatch):
    entrar(cliente, "chefe@gexcorp.com.br")
    assert cliente.get("/v1/me").json()["papel"] == "admin"

    monkeypatch.setenv("ATHENA_ADMINS", "outra@gexcorp.com.br")
    modulo_settings.get_settings.cache_clear()

    assert cliente.get("/v1/me").json()["papel"] == "analista"
    assert cliente.get("/v1/agente/eventos").status_code == 403
