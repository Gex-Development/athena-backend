import pytest

from athena.ferramentas.externo import NOTA, termos_da_busca
from athena.ferramentas.planilhas import buscar
from athena.planilhas import grade
from tests.planilhas_falsas import AbaFalsa, Planilhas, celula

UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30


@pytest.fixture
def base():
    base = Planilhas(buscar.ferramenta)
    base.ligar(
        UMA,
        "Produtos",
        AbaFalsa(
            "Catálogo",
            ["Produto", "Página", "Página"],
            ["GlucoX", "ver", celula("outra", "https://loja.com/cart")],
            ["GlucoX Plus", "Reembolso GLUCOX, glucox", "x" * 700],
        ),
    )
    base.ligar(OUTRA, "Políticas", AbaFalsa("Regras", ["Tema"], ["Reembolso em 60 dias"]))
    return base


def test_acha_a_linha_com_colunas_links_e_onde_esta(base):
    assert base.usar(termos="glucox VER") == {
        "termos": ["glucox", "ver"],
        "total": 1,
        "resultados": [
            {
                "planilha": "Produtos",
                "aba": "Catálogo",
                "linha": 2,
                "dados": {"Produto": "GlucoX", "Página": "ver", "Página (C)": "outra"},
                "links": [{"coluna": "Página", "url": "https://loja.com/cart", "checkout": True}],
            }
        ],
        "nota": NOTA,
    }


def test_quem_tem_mais_ocorrencias_vem_primeiro_e_o_valor_longo_e_cortado(base):
    saida = base.usar(termos="glucox")

    assert [linha["linha"] for linha in saida["resultados"]] == [3, 2]
    assert saida["resultados"][0]["dados"]["Página (C)"] == "x" * 600 + "… [+100 caracteres]"
    aviso = base.usar(termos="glucox", limite=1)["aviso"]
    assert aviso.startswith("Há 2 linhas; aqui vão as 1 primeiras.")


def test_sem_linha_com_todos_os_termos_voltam_as_que_tem_mais(base):
    saida = base.usar(termos="reembolso 60 inexistente")

    assert [linha["aba"] for linha in saida["resultados"]] == ["Regras"]
    assert saida["parcial"] == "Nenhuma linha tem todos os termos; estas têm 2 de 3."


def test_busca_so_na_planilha_ou_na_aba_pedida(base):
    assert base.usar(termos="reembolso", planilha="Produtos")["total"] == 1
    assert base.usar(termos="reembolso", aba="regras")["total"] == 1
    assert base.usar(termos="reembolso", aba="nada")["erro"].startswith('Não há aba chamada "nada"')


def test_nada_encontrado_e_sem_termos(base):
    assert base.usar(termos="inexistente")["aviso"].startswith(
        "Nada encontrado para esses termos em 2 aba(s)."
    )
    assert base.usar(termos=" , ") == {"erro": buscar.SEM_TERMOS}


def test_o_que_nao_foi_lido_aparece_no_resultado(base, monkeypatch):
    monkeypatch.setattr(grade, "MAX_CELULAS", 26 * 2)
    del base.google.planilhas[OUTRA]

    saida = base.usar(termos="plus")

    assert saida["naoPesquisado"] == [
        {"planilha": "Produtos", "aba": "Catálogo", "pesquisadoAteALinha": 2}
    ]
    assert [erro["planilha"] for erro in saida["erros"]] == ["Políticas"]
    assert saida["aviso"].startswith("Nada encontrado na parte pesquisada de 1 aba(s),")


@pytest.mark.parametrize(
    ("limite", "linhas"), [(None, 8), (0, 8), ("3", 3), (3.0, 3), (99, 25), (-1, 8)]
)
def test_limite_de_linhas(base, limite, linhas):
    base.ligar(UMA, "Produtos", AbaFalsa("Aba", ["N"], *(["achado"] for _ in range(40))))

    assert len(base.usar(termos="achado", limite=limite)["resultados"]) == linhas


def test_resultado_grande_para_antes_do_teto(base):
    base.ligar(UMA, "Produtos", AbaFalsa("Aba", ["N"], *(["a" * 600] * 5 for _ in range(25))))

    saida = base.usar(termos="aaa", limite=25)

    assert (saida["total"], len(saida["resultados"])) == (25, 5)


def test_termos_sem_acento_sem_pontuacao_e_sem_palavra_vazia():
    assert termos_da_busca('de "Reembolso", reembolso; GlucoX!') == ["reembolso", "glucox"]
    assert termos_da_busca("de o") == ["de", "o"]
    assert len(termos_da_busca(" ".join(f"t{n}" for n in range(20)))) == 12
