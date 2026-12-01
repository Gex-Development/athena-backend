import json

import pytest

from athena.agentes.ferramentas import funcoes_do_atendimento
from athena.config.settings import Settings
from athena.ferramentas.planilhas import listar
from tests.planilhas_falsas import CAMPOS, AbaFalsa, Planilhas

NOMES = ["planilha_listar", "planilha_buscar", "planilha_produto", "produto_ficha", "planilha_ler"]
ARGUMENTOS = {
    "planilha_buscar": {"termos": "A"},
    "planilha_produto": {"produto": "A"},
    "produto_ficha": {"produto": "A"},
}


def das_planilhas(base, **campos):
    settings = Settings(database_url="postgresql://u:s@h/db", **campos)
    funcoes = funcoes_do_atendimento(settings, base.engine, planilhas=base.google.http)
    return {f.name: f for f in funcoes if f.name in NOMES}


@pytest.fixture
def base():
    base = Planilhas(listar.ferramenta)
    base.ligar("1" + "a" * 30, "Base", AbaFalsa("Aba", ["Produto", "Fulfillment"], ["A", "B"]))
    return base


def test_o_agente_usa_as_cinco_ferramentas_das_planilhas(base):
    funcoes = das_planilhas(base, **CAMPOS)

    saidas = {
        nome: json.loads(funcao.entrypoint(**ARGUMENTOS.get(nome, {})))
        for nome, funcao in funcoes.items()
    }
    assert list(saidas) == NOMES
    assert saidas["planilha_listar"]["abas"] == 1
    assert saidas["planilha_buscar"]["total"] == 1
    assert saidas["planilha_produto"]["fulfillments"][0]["nome"] == "B"
    assert saidas["produto_ficha"]["encontrada"] is False
    assert saidas["planilha_ler"]["rowCount"] == 1


def test_o_conteudo_abrir_do_agente_usa_a_conta_conectada(base):
    settings = Settings(database_url="postgresql://u:s@h/db", **CAMPOS)
    funcoes = funcoes_do_atendimento(settings, base.engine, planilhas=base.google.http)
    abrir = next(f for f in funcoes if f.name == "conteudo_abrir")

    saida = json.loads(abrir.entrypoint(alvo="1" + "a" * 30))

    assert "Arquivo não encontrado" in saida["erro"]
    assert base.google.pedidos[-1].url.path == "/drive/v3/files/1" + "a" * 30


@pytest.mark.parametrize("falta", CAMPOS)
def test_sem_o_cliente_configurado_as_ferramentas_nao_aparecem(base, falta):
    assert das_planilhas(base, **(CAMPOS | {falta: None})) == {}
