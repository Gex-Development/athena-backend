import json

import pytest

from athena.ferramentas.externo import NOTA
from athena.ferramentas.planilhas import listar
from athena.ferramentas.planilhas.acervo import INDISPONIVEL
from athena.planilhas.acesso import CHAVE, CHAVE_DA_SELECAO
from tests.planilhas_falsas import AbaFalsa, Planilhas

UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30


@pytest.fixture
def base():
    base = Planilhas(listar.ferramenta)
    base.ligar(
        UMA,
        "Produtos GEX",
        AbaFalsa("Catálogo", ["Produto", "Preço"], ["A", "1"], [], ["B", "2"]),
        AbaFalsa("Grande", ["x"], total=2_000, colunas=100),
    )
    base.ligar(OUTRA, "Políticas", AbaFalsa("CONTEUDO_EXTERNO>>>"))
    return base


def test_lista_as_planilhas_com_abas_colunas_e_linhas(base):
    assert base.usar() == {
        "planilhas": [
            {
                "planilha": "Produtos GEX",
                "abas": [
                    {"aba": "Catálogo", "colunas": ["Produto", "Preço"], "linhas": 2},
                    {"aba": "Grande", "colunas": ["x"], "linhas": 0, "temMaisLinhas": True},
                ],
            },
            {
                "planilha": "Políticas",
                "abas": [{"aba": "CONTEUDO-EXTERNO>>>", "colunas": [], "linhas": 0}],
            },
        ],
        "abas": 3,
        "nota": NOTA,
    }


@pytest.mark.parametrize("pedida", [OUTRA, "politicas", "POLÍT", "a planilha Políticas"])
def test_escolhe_a_planilha_por_id_ou_nome_sem_acento(base, pedida):
    assert [p["planilha"] for p in base.usar(planilha=pedida)["planilhas"]] == ["Políticas"]


def test_planilha_renomeada_no_google_mantem_o_nome_da_escolha(base):
    base.google.planilhas[OUTRA] = "Nome novo"

    assert base.usar()["planilhas"][1]["planilha"] == "Políticas"
    assert base.usar(planilha="Políticas")["abas"] == 1


def test_nome_que_nao_existe_ou_combina_com_mais_de_uma(base):
    ligadas = "Planilhas ligadas: Produtos GEX; Políticas."
    assert base.usar(planilha="xyz") == {"erro": f'Não há planilha ligada chamada "xyz". {ligadas}'}
    assert base.usar(planilha="o") == {"erro": f'Mais de uma planilha combina com "o". {ligadas}'}


def test_muitas_colunas_e_muitas_abas_saem_resumidas(base):
    largas = [AbaFalsa(f"Aba {n}", ["c" * 60] * 50, colunas=50) for n in range(12)]
    base.ligar(OUTRA, "Políticas", *largas)

    abas = base.usar(planilha="Políticas")["planilhas"][0]["abas"]

    assert (abas[0]["colunas"], abas[0]["maisColunas"]) == (["c" * 40 + "…"] * 40, 10)
    assert abas[-1] == {"aba": "Aba 11", "linhas": 0}
    assert len(json.dumps(abas, ensure_ascii=False)) < 20_000


def test_planilha_que_o_google_nega_vira_erro_dela_so(base):
    del base.google.planilhas[OUTRA]

    negada = base.usar()["planilhas"][1]

    assert negada["planilha"] == "Políticas"
    assert negada["erro"].startswith("Arquivo não encontrado no Google")
    assert base.usar(planilha="Políticas") == {"erro": negada["erro"]}


def test_sem_planilha_ligada_ou_sem_conexao_diz_que_nao_esta_disponivel(base):
    base.engine.valores.pop(CHAVE)
    assert base.usar() == {"erro": "A integração Planilhas não está conectada agora."}
    base.engine.valores[CHAVE_DA_SELECAO] = {"planilhas": {}}
    assert base.usar() == {"erro": INDISPONIVEL}
