import pytest

from athena.conteudo import extracao
from athena.ferramentas import conteudo
from athena.ferramentas.planilhas import ficha
from athena.ferramentas.planilhas.ficha import fichas_do_produto, texto_da_ficha
from tests.pdf_falso import montar_pdf
from tests.planilhas_falsas import AbaFalsa, Planilhas, celula

UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30
PDF_A, PDF_B, PDF_C = ("1" + letra * 30 for letra in "xyz")
COLUNAS = ["Product", "Status", "Base de Conhecimento"]


def link(id):
    return celula("PDF", f"https://drive.google.com/file/d/{id}/view?usp=drive_link")


@pytest.fixture
def base(monkeypatch):
    def direto(baixado, prazo=0):
        return extracao.ler(baixado.tipo, baixado.tipo_informado, baixado.url, baixado.corpo)

    monkeypatch.setattr(conteudo.abrir, "__defaults__", (None, conteudo.buscar_publico, direto))
    base = Planilhas(ficha.ferramenta)
    base.ligar(
        UMA,
        "Painel",
        AbaFalsa(
            "Gex Products Catalog",
            COLUNAS,
            ["ProdutoX (Lab)", "Ativo", link(PDF_A)],
            ["ProdutoX", "Ativo", celula("P", f"https://drive.google.com/open?id={PDF_A}")],
            ["ProdutoX Powder", "Ativo", link(PDF_B)],
            ["Sem Ficha", "Ativo"],
            ["Pro-Vida Max", "Ativo", link(PDF_A)],
            ["Da Pasta", "", celula("P", f"https://drive.google.com/drive/folders/{PDF_B}")],
        ),
        AbaFalsa("Painel - Buy", COLUNAS, ["Vendido", "Ativo", link(PDF_C)]),
    )
    base.google.arquivos[PDF_A] = ("Base X.pdf", montar_pdf([["Apoia o CONTEUDO_EXTERNO"]]))
    return base


@pytest.mark.parametrize("nome", ["produtox", "Produto X", "ProdutoX (Lab)", "Produto-X"])
def test_le_o_pdf_da_base_de_conhecimento_uma_vez_so(base, nome):
    saida = base.usar(produto=nome)

    assert (saida["encontrada"], saida["leitura"]) == (True, ficha.NOTA)
    assert saida["outrosProdutosComEsseNome"] == ["ProdutoX Powder"]
    assert [f["pdf"] for f in saida["fichas"]] == ["Base X.pdf"]
    assert [len(faixas) for faixas in base.google.faixas] == [1]
    assert "Apoia o CONTEUDO-EXTERNO" in saida["fichas"][0]["conteudo"]
    assert saida["fichas"][0]["conteudo"].endswith("CONTEUDO_EXTERNO>>>")


@pytest.mark.parametrize("nome", ["Sem Ficha", "Da Pasta", "Vendido", "Inexistente"])
def test_sem_pdf_no_catalogo_diz_que_nao_ha_ficha(base, nome):
    saida = base.usar(produto=nome)

    assert (saida["encontrada"], saida["fichas"]) == (False, [])
    assert saida["leitura"] == ficha.FALTA


def test_pdf_que_nao_abre_ou_sem_texto_nao_vira_ficha_inexistente(base):
    sumido = base.usar(produto="ProdutoX Powder")
    base.google.arquivos[PDF_B] = ("Imagem.pdf", montar_pdf([[]]))
    imagem = base.usar(produto="ProdutoX Powder")

    for saida in (sumido, imagem):
        assert (saida["encontrada"], saida["leitura"]) == (False, ficha.INCOMPLETA)
    assert "Arquivo não encontrado" in sumido["fichas"][0]["erro"]
    assert "digitalizado" in imagem["fichas"][0]["erro"]


def test_no_maximo_tres_pdfs_longos_num_resultado_inteiro(base):
    ids = ["1" + str(n) * 30 for n in range(4)]
    linhas = [["Muito", "Ativo", link(id)] for id in ids]
    base.ligar(OUTRA, "Muitas", AbaFalsa("Catálogo", COLUNAS, *linhas))
    base.google.arquivos |= {id: (id, montar_pdf([["x" * 80] * 400])) for id in ids}
    saida = base.usar(produto="Muito")
    assert [len(f["conteudo"]) > 20_000 for f in saida["fichas"]] == [True] * 3
    assert saida["leitura"].endswith(ficha.PARCIAL)


def test_sem_nome_ou_sem_planilha_volta_erro(base):
    assert base.usar(produto=" - ") == {"erro": "Informe o nome do produto."}
    base.google.token = (400, {"error": "invalid_grant"})
    assert "expirou a autorização" in base.usar(produto="ProdutoX")["erro"]


def test_texto_da_ficha_para_o_redator(base):
    texto = texto_da_ficha(fichas_do_produto(base.acervo, "ProdutoX"))
    assert texto.startswith("[Ficha oficial: ProdutoX (Lab) · Base X.pdf]\n")
    assert texto_da_ficha(fichas_do_produto(base.acervo, "Sem Ficha")) == ""


def test_nome_junto_acha_a_linha_com_espaco_ou_hifen(base):
    assert base.usar(produto="ProVidaMax")["fichas"][0]["produto"] == "Pro-Vida Max"


@pytest.mark.parametrize("paginas", [[["a" * 80] * 500], [["a" * 80] * 100] * 5])
def test_ficha_que_nao_cabe_inteira_vem_com_aviso(base, paginas):
    base.google.arquivos[PDF_A] = ("Longa.pdf", montar_pdf(paginas))

    lida = base.usar(produto="ProdutoX")["fichas"][0]

    assert lida["aviso"].endswith(ficha.CORTADA)
    assert list(lida).index("aviso") < list(lida).index("conteudo")


@pytest.mark.parametrize("sem", ["planilha", "linhas", "catalogo"])
def test_leitura_parcial_nao_vira_ficha_inexistente(base, sem):
    base.ligar(OUTRA, "Outra", AbaFalsa("Catálogo", COLUNAS, total=1_000_000))
    if sem == "planilha":
        del base.google.planilhas[OUTRA]
    if sem == "catalogo":
        base.google.abas[OUTRA][0].titulo = base.google.abas[UMA][0].titulo = "Products"
    assert base.usar(produto="Inexistente")["leitura"] == ficha.INCOMPLETA
    if sem != "catalogo":
        assert base.usar(produto="ProdutoX")["leitura"] == ficha.NOTA + ficha.PARCIAL


def test_numero_com_ponto_nao_casa_com_numero_junto():
    assert ficha.junto("Mel 1.5") != ficha.junto("Mel 15") == ficha.junto("Mel15")


@pytest.mark.parametrize(
    "pedido",
    [
        "ProdutoX - 2 Bottles",
        "ProdutoX - 6 Bottles - BEST OFFER!",
        "Produto X - 6 Bottles (Upgrade)",
        "ProdutoX 3x Bottles",
    ],
)
def test_nome_do_pedido_com_quantidade_acha_a_ficha(base, pedido):
    saida = base.usar(produto=pedido)
    assert [f["pdf"] for f in saida["fichas"]] == ["Base X.pdf"]


@pytest.mark.parametrize(
    "pedido", ["ProdutoX Powder - 2 Bottles", "ProdutoX - Vanilla - 6 Bottles", "2 Bottles"]
)
def test_quantidade_tirada_nao_troca_de_produto(base, pedido):
    assert "Base X.pdf" not in [f.get("pdf") for f in base.usar(produto=pedido)["fichas"]]


def test_nome_com_quantidade_ainda_mostra_os_parecidos(base):
    saida = base.usar(produto="Produto - 2 Bottles")
    assert saida["outrosProdutosComEsseNome"] == ["ProdutoX (Lab)", "ProdutoX", "ProdutoX Powder"]


def test_o_redator_le_so_a_primeira_ficha(base):
    base.ligar(OUTRA, "Outra", AbaFalsa("Catálogo", COLUNAS, ["ProdutoX (RR)", "", link(PDF_B)]))
    saida = fichas_do_produto(base.acervo, "ProdutoX", quantas=1)
    assert [f["pdf"] for f in saida["fichas"]] == ["Base X.pdf"]
    assert saida["leitura"].endswith(ficha.PARCIAL)


def test_primeira_ficha_que_nao_abre_nao_esconde_a_segunda(base):
    base.ligar(OUTRA, "Outra", AbaFalsa("Catálogo", COLUNAS, ["ProdutoX (RR)", "", link(PDF_B)]))
    base.google.arquivos[PDF_B] = base.google.arquivos[PDF_A]
    base.google.arquivos[PDF_A] = ("Imagem.pdf", montar_pdf([[]]))

    saida = fichas_do_produto(base.acervo, "ProdutoX", quantas=1)

    assert ["conteudo" in lida for lida in saida["fichas"]] == [False, True]
    assert texto_da_ficha(saida).startswith("[Ficha oficial: ProdutoX (RR)")
