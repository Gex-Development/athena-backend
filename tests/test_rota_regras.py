import pytest
from fastapi.testclient import TestClient

from athena.api import regras
from athena.api.app import app
from athena.config import settings as modulo_settings
from athena.config.banco import get_engine
from athena.conhecimento import carga
from athena.conhecimento.padroes import padroes_etiquetados, secoes_dos_padroes
from athena.conhecimento.regras import secoes_atuais
from athena.eventos.registro import TipoEvento, listar
from athena.ferramentas.conhecimento import buscar_conhecimento
from tests import test_eventos, test_regras
from tests.test_base_conhecimento import CUSTO
from tests.test_rota_planilhas import entrar

banco, base, engine = test_regras.banco, test_regras.base, test_regras.engine
ROTA = "/v1/agente/regras"
ITEM, RESTAURAR = f"{ROTA}/item", f"{ROTA}/restaurar"
CHEFE, ANALISTA = "chefe@gexcorp.com.br", "analista@gexcorp.com.br"


@pytest.fixture
def cliente(banco, base, monkeypatch):
    monkeypatch.setenv("ATHENA_ADMINS", CHEFE)
    monkeypatch.setenv("ATHENA_OPENROUTER_API_KEY", "chave-inventada")
    modulo_settings.get_settings.cache_clear()
    http = base[0].vector_db.embedder.cliente
    app.dependency_overrides |= {get_engine: lambda: banco, regras.http_do_embedding: lambda: http}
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


@test_eventos.precisa_banco
def test_admin_edita_a_regra_que_vale_na_leitura_seguinte_e_fica_no_historico(cliente, banco, base):
    montada = base[0]
    pares = padroes_etiquetados()
    secao = pares[0][0]
    titulo = {"titulo": secao.titulo}
    primeira = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    segunda = primeira.replace("45", "60")
    assert carga.carregar_base(montada, pares) == []
    entrar(cliente, CHEFE)

    salvas = [cliente.put(ITEM, json=titulo | {"texto": texto}) for texto in (primeira, segunda)]
    repetida = cliente.put(ITEM, json=titulo | {"texto": segunda})

    assert [resposta.json() for resposta in salvas] == [titulo | {"alterada": True}] * 2
    assert (repetida.status_code, repetida.json()) == (200, titulo | {"alterada": False})
    lida = cliente.get(ITEM, params=titulo).json()
    assert (lida["texto"], lida["alteradoPor"]) == (segunda, CHEFE)
    achados = buscar_conhecimento(test_regras.PERGUNTA, secoes_atuais(banco)).trechos
    assert [trecho.texto for trecho in achados] == [segunda]
    assert test_regras.na_base(montada)[secao.titulo] == segunda
    lista = cliente.get(ROTA).json()["itens"]
    assert len(lista) == len(secoes_dos_padroes())
    assert lista[0] == lida
    assert lista[1] == dict(vars(pares[1][0]), alteradoPor=None, alteradoEm=None, apagada=False)
    custos = [evento.dados.get("custoUsd") for evento in listar(banco, tipo=TipoEvento.PASSO)]
    assert custos == [pytest.approx(CUSTO)] * 2


@test_eventos.precisa_banco
def test_quem_nao_e_admin_nao_edita_e_pedido_recusado_nao_grava(cliente, banco):
    secao = secoes_dos_padroes()[0]
    pedido = {"titulo": "Regra nova do painel", "texto": "Texto."}
    parecido = {"titulo": secao.titulo.swapcase(), "texto": "Texto."}

    sem_sessao = cliente.put(ITEM, json=pedido)
    entrar(cliente, ANALISTA)
    barradas = [cliente.put(ITEM, json=pedido), cliente.get(ROTA)]
    barradas += [cliente.get(rota, params={"titulo": secao.titulo}) for rota in (ITEM,)]
    entrar(cliente, CHEFE)
    so_titulo = cliente.put(ITEM, json=pedido | {"texto": "## Regra nova do painel\n"})
    recusadas = [cliente.put(ITEM, json=parecido), cliente.get(ITEM, params=pedido), so_titulo]

    assert (sem_sessao.status_code, sem_sessao.json()["code"]) == (401, "unauthorized")
    assert [(r.status_code, r.json()["code"]) for r in barradas] == [(403, "forbidden")] * 3
    assert [(r.status_code, r.json()["code"]) for r in recusadas] == [
        (409, "titulo_parecido"),
        (404, "not_found"),
        (422, "invalid_request"),
    ]
    assert "além da linha de título" in so_titulo.json()["error"]
    assert test_regras.ler_historico(banco) == []
    assert secoes_atuais(banco) is secoes_dos_padroes()


@test_eventos.precisa_banco
def test_admin_apaga_e_restaura_a_regra_com_historico(cliente, banco, base):
    secao = secoes_dos_padroes()[0]
    titulo = {"titulo": secao.titulo}
    assert carga.carregar_base(base[0], padroes_etiquetados()) == []
    entrar(cliente, CHEFE)

    apagada = cliente.delete(ITEM, params=titulo)
    lida = cliente.get(ITEM, params=titulo).json()
    editada = cliente.put(ITEM, json=titulo | {"texto": "Texto novo."})
    restaurada = cliente.post(RESTAURAR, json=titulo)
    inexistente = cliente.post(RESTAURAR, json={"titulo": "Regra que não existe"})

    assert apagada.json() == titulo | {"alterada": True}
    assert (lida["apagada"], lida["texto"], lida["alteradoPor"]) == (True, secao.texto, CHEFE)
    assert (editada.status_code, editada.json()["code"]) == (409, "regra_apagada")
    assert restaurada.json() == titulo | {"alterada": True}
    assert (inexistente.status_code, inexistente.json()["code"]) == (404, "not_found")
    assert cliente.get(ITEM, params=titulo).json()["apagada"] is False
    itens = test_regras.ler_historico(banco)
    assert [(item.acao, item.alterado_por) for item in itens] == [
        ("restaurar", CHEFE),
        ("apagar", CHEFE),
    ]
