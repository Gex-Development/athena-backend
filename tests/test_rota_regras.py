import pytest
from fastapi.testclient import TestClient

from athena.api.app import app
from athena.config import settings as modulo_settings
from athena.config.banco import get_engine
from athena.conhecimento.padroes import secoes_dos_padroes
from tests import test_eventos, test_regras
from tests.test_rota_planilhas import entrar

banco, engine = test_regras.banco, test_regras.engine
ROTA = "/v1/agente/regras"
ITEM = f"{ROTA}/item"
CHEFE, ANALISTA = "chefe@gexcorp.com.br", "analista@gexcorp.com.br"


@pytest.fixture
def cliente(banco, monkeypatch):
    monkeypatch.setenv("ATHENA_ADMINS", CHEFE)
    modulo_settings.get_settings.cache_clear()
    app.dependency_overrides |= {get_engine: lambda: banco}
    yield TestClient(app)
    app.dependency_overrides.clear()
    modulo_settings.get_settings.cache_clear()


@test_eventos.precisa_banco
def test_admin_le_as_regras_do_arquivo_e_as_salvas(cliente, banco):
    secao, apagada = secoes_dos_padroes()[0], secoes_dos_padroes()[1]
    salva = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    with banco.begin() as conexao:
        linhas = ((secao.titulo, salva, False), (apagada.titulo, apagada.texto, True))
        for titulo, regra, sumiu in linhas:
            dados = {"titulo": titulo, "regra": regra, "apagada": sumiu}
            conexao.execute(test_regras.GRAVAR, dados)
    entrar(cliente, CHEFE)

    lista = cliente.get(ROTA).json()["itens"]
    lida = cliente.get(ITEM, params={"titulo": secao.titulo}).json()
    fora = cliente.get(ITEM, params={"titulo": apagada.titulo}).json()
    sumida = cliente.get(ITEM, params={"titulo": "Regra que não existe"})

    assert len(lista) == len(secoes_dos_padroes()) and lista[0] == lida
    assert (lida["texto"], lida["alteradoPor"], lida["apagada"]) == (salva, "ana@gex.test", False)
    assert (fora["texto"], fora["apagada"]) == (apagada.texto, True)
    assert lista[2] == dict(
        vars(secoes_dos_padroes()[2]), alteradoPor=None, alteradoEm=None, apagada=False
    )
    assert (sumida.status_code, sumida.json()["code"]) == (404, "not_found")


@test_eventos.precisa_banco
def test_so_admin_le_as_regras(cliente):
    sem_sessao = cliente.get(ROTA)
    entrar(cliente, ANALISTA)
    titulo = {"titulo": secoes_dos_padroes()[0].titulo}
    barradas = [cliente.get(ROTA), cliente.get(ITEM, params=titulo)]

    assert (sem_sessao.status_code, sem_sessao.json()["code"]) == (401, "unauthorized")
    assert [(r.status_code, r.json()["code"]) for r in barradas] == [(403, "forbidden")] * 2
