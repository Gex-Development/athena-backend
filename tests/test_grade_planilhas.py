import pytest

from athena.planilhas import google as modulo_google
from athena.planilhas import grade as modulo
from athena.planilhas.google import ErroGoogle
from athena.planilhas.grade import Leitor, letra_da_coluna
from tests.planilhas_falsas import AbaFalsa, Google, celula

ID = "1" + "a" * 30


def ler(google, *abas):
    google.planilhas, google.abas = {ID: "Base"}, {ID: list(abas)}
    leitor = Leitor(google.http, "acesso")
    return leitor.abas(ID, leitor.folhas(ID))


def test_le_todas_as_abas_de_grade_em_ordem_com_cabecalho_e_links():
    google = Google()
    abas = ler(
        google,
        AbaFalsa("D'água", [], ["Produto", "", "Link"], ["A", "", celula("ver", "https://x.com")]),
        AbaFalsa("Gráfico", tipo="OBJECT"),
        AbaFalsa("Vazia"),
    )

    assert [aba.folha.titulo for aba in abas] == ["D'água", "Vazia"]
    assert (abas[0].linha_do_cabecalho, abas[0].cabecalho) == (2, ["Produto", "B", "Link"])
    assert [(linha.numero, linha.valores) for linha in abas[0].dados] == [(3, ["A", "", "ver"])]
    assert abas[0].dados[0].links[0].url == "https://x.com"
    assert (abas[1].cabecalho, abas[1].dados, abas[1].tem_mais) == ([], [], False)
    assert google.faixas == [["'D''água'!A1:Z1000", "'Vazia'!A1:Z1000"]]


def test_le_de_seis_em_seis_abas():
    google = Google()
    abas = ler(google, *(AbaFalsa(f"Aba {n}", [str(n)]) for n in range(8)))

    assert [aba.cabecalho for aba in abas] == [[str(n)] for n in range(8)]
    assert [len(faixas) for faixas in google.faixas] == [6, 2]


def test_limite_de_celulas_por_aba_avisa_que_ha_mais_e_a_janela_le_o_resto(monkeypatch):
    monkeypatch.setattr(modulo, "MAX_CELULAS", 40)
    google = Google()
    linhas = [["Nome", "x"], *([str(n), "y"] for n in range(2, 31))]
    [aba] = ler(google, AbaFalsa("Longa", *linhas, total=30, colunas=2))
    janela = Leitor(google.http, "acesso").janela(ID, aba.folha, 25)

    assert (aba.lida_ate, aba.tem_mais, aba.dados[-1].numero) == (20, True, 20)
    assert (janela.lida_ate, janela.tem_mais, janela.cabecalho) == (30, False, ["Nome", "x"])
    assert google.faixas[-1] == ["'Longa'!A1:B10", "'Longa'!A25:B30"]
    assert janela.dados[-1].numero == 30


def test_coluna_e_celula_alem_do_limite_ficam_de_fora():
    [aba] = ler(Google(), AbaFalsa("Larga", ["c"] * 120, ["x" * 9_000], colunas=120))

    assert len(aba.cabecalho) == 100
    assert len(aba.dados[0].valores[0]) == 8_000
    assert [letra_da_coluna(n) for n in (0, 25, 26, 99)] == ["A", "Z", "AA", "CV"]


def test_resposta_grande_demais_e_lida_uma_aba_por_vez(monkeypatch):
    google = Google()
    abas = [AbaFalsa(nome, ["Nome"], *([f"{nome}{n}"] for n in range(40))) for nome in "AB"]
    monkeypatch.setattr(modulo_google, "TETO", 2_000)

    lidas = ler(google, *abas)

    assert [len(aba.dados) for aba in lidas] == [40, 40]
    assert google.faixas == [["'A'!A1:Z1000", "'B'!A1:Z1000"], ["'A'!A1:Z1000"], ["'B'!A1:Z1000"]]
    monkeypatch.setattr(modulo_google, "TETO", 400)
    with pytest.raises(ErroGoogle, match="too_large"):
        ler(google, AbaFalsa("C", ["x" * 500]))
