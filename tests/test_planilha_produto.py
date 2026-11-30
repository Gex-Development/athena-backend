import pytest

from athena.ferramentas.planilhas import produto
from athena.ferramentas.planilhas.produto import plataforma_da_aba
from athena.planilhas import grade
from tests.planilhas_falsas import AbaFalsa, Planilhas, celula

UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30
SITE = "https://loja.exemplo.com"
COLUNAS = ("Landing Page", "Área VIP", "Thank You", "Página Bônus", "FAQ")
PAPEIS = ("landingPage", "areaMembros", "paginaObrigado", "paginaBonus", "faq")
PAGINAS = {papel: f"{SITE}/{papel}" for papel in PAPEIS}


@pytest.fixture
def base():
    base = Planilhas(produto.ferramenta)
    base.ligar(
        UMA,
        "Painel",
        AbaFalsa(
            "Products Catalog",
            ["Product", "Fulfillment", "Status", *COLUNAS],
            ["ProdutoX (Lab)", "Depósito C", "Ativo", *PAGINAS.values()],
            ["ProdutoX Powder", "Depósito C"],
        ),
        AbaFalsa(
            "Painel - Buy",
            ["Produtos", "FulFillment", "DTC", "Upsell 1", "Upsell 2", "DTC"],
            ["PRODUTOX", "Depósito A", f"{SITE}/buy", celula("1", "https://u1.com"), SITE, SITE],
        ),
        AbaFalsa("Painel Amazon", ["Produto", "Fulfillment", "DTC"], ["ProdutoX", "", "Pendente"]),
        AbaFalsa("Trademark", ["Produto", "Status"], ["ProdutoX", "Ativo"]),
    )
    return base


def test_sem_plataforma_traz_todas_as_abas_com_o_catalogo_por_ultimo(base):
    saida = base.usar(produto="produtox")
    assert [linha["plataforma"] for linha in saida["linhas"]] == ["BuyGoods", "Amazon", "catálogo"]
    onde = {"planilha": "Painel", "aba": "Products Catalog", "linha": 2}
    nomes = {"produto": "ProdutoX (Lab)", "fulfillment": "Depósito C", "status": "Ativo"}
    catalogo = {"plataforma": "catálogo", "outrasPaginas": PAGINAS} | onde | nomes
    assert saida["linhas"][2] == catalogo
    assert saida["fulfillments"] == [
        {"nome": "Depósito A", "onde": ["BuyGoods: PRODUTOX"]},
        {"nome": "Depósito C", "onde": ["catálogo: ProdutoX (Lab) (Ativo)"]},
    ]
    assert saida["outrosProdutosComEsseNome"] == ["ProdutoX Powder"]
    assert saida["leitura"].startswith("Fulfillment: 2 diferentes na planilha (Depósito A, ")
    assert "liste a de cada plataforma" in saida["leitura"]


@pytest.mark.parametrize("nome", ["ProdutoX", "ProdutoX (Lab)"])
def test_com_a_plataforma_do_pedido_so_a_aba_dela_vale(base, nome):
    saida = base.usar(produto=nome, plataforma="buygoods")
    assert saida["plataformaPedida"] == "BuyGoods"
    assert [linha["paginaDeVendas"] for linha in saida["linhas"]] == [f"{SITE}/buy"]
    assert saida["linhas"][0]["upsells"] == ["https://u1.com", SITE]
    assert saida["outrasPlataformas"] == ["Amazon", "catálogo"]
    assert saida["leitura"].startswith("Fulfillment do pedido: Depósito A (aba da BuyGoods).")
    assert "Página de vendas (BuyGoods)" in saida["leitura"]


def test_sem_fulfillment_sem_pagina_ou_sem_linha_na_aba_da_plataforma(base):
    leitura = base.usar(produto="ProdutoX", plataforma="Amazon")["leitura"]
    assert leitura.startswith("Fulfillment: a aba da Amazon não tem fulfillment preenchido")
    assert 'Sem página de vendas (DTC) para Amazon nesta planilha (está "Pendente").' in leitura
    saida = base.usar(produto="ProdutoX", plataforma="Digistore24")
    assert len(saida["linhas"]) == 3
    assert "Sem página de vendas (DTC) para Digistore24 nesta planilha." in saida["leitura"]


def test_produto_que_nao_existe_e_sem_nome(base):
    saida = base.usar(produto="Inexistente")
    assert (saida["linhas"], saida["leitura"]) == ([], produto.NENHUMA)
    assert base.usar(produto=" - ") == {"erro": "Informe o nome do produto."}


def test_o_que_nao_foi_lido_aparece_no_resultado(base, monkeypatch):
    base.ligar(OUTRA, "Outra")
    del base.google.planilhas[OUTRA]
    monkeypatch.setattr(grade, "MAX_CELULAS", 26 * 2)

    saida = base.usar(produto="ProdutoX", plataforma="Amazon")
    assert saida["erros"][0]["planilha"] == "Outra"
    assert len(saida["naoPesquisado"]) == 4
    assert saida["leitura"].endswith(produto.INCOMPLETA)
    assert produto.INCOMPLETA not in base.usar(produto="ProdutoX", plataforma="Buy")["leitura"]


def test_resultado_grande_para_antes_do_teto_e_avisa(base):
    linhas = (["Produto", "DTC"], ["ProdutoZ", f"{SITE}/{'u' * 900}"])
    base.ligar(OUTRA, "Muitas", *(AbaFalsa(f"Aba {n}", *linhas) for n in range(40)))
    saida = base.usar(produto="ProdutoZ")
    assert (saida["aviso"], len(saida["linhas"])) == ("São 40 linhas; aqui vão 17.", 17)


def test_plataforma_de_cada_aba():
    abas = ["Painel - Digi", "Painel - Cart", "Perfect Pay", "Painel - Pag", "Catálogo", "Buyers"]
    plataformas = ["Digistore24", "Cartpanda", "PerfectPay", "PagAmerican", "catálogo", None]
    assert [plataforma_da_aba(aba) for aba in abas] == plataformas
