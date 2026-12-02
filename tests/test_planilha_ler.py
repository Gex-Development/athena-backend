import pytest

from athena.ferramentas.externo import NOTA
from athena.ferramentas.planilhas import ler
from athena.planilhas import grade
from tests.planilhas_falsas import AbaFalsa, Planilhas, celula

UMA, OUTRA = "1" + "a" * 30, "1" + "b" * 30


def linhas(quantas):
    return [["Nome", "Preço base"], *([f"n{n}", str(n)] for n in range(2, quantas + 1))]


@pytest.fixture
def base():
    base = Planilhas(ler.ferramenta)
    base.ligar(UMA, "Produtos", AbaFalsa("Preços", *linhas(300)))
    return base


def numeros(saida):
    return [linha["linha"] for linha in saida["linhas"]]


def test_le_o_intervalo_com_colunas_links_e_cabecalho(base):
    aba = AbaFalsa("Preços", ["Nome", "Site"], ["A", celula("ver", "https://a.com")])
    base.ligar(UMA, "Produtos", aba)

    assert base.usar(linhas="2-3") == {
        "planilha": "Produtos",
        "aba": "Preços",
        "colunas": ["Nome", "Site"],
        "linhaDoCabecalho": 1,
        "intervalo": "2-3",
        "linhas": [
            {
                "linha": 2,
                "dados": {"Nome": "A", "Site": "ver"},
                "links": [{"coluna": "Site", "url": "https://a.com"}],
            }
        ],
        "rowCount": 1,
        "nota": NOTA,
    }


@pytest.mark.parametrize(
    ("pedido", "de", "ate"),
    [(None, 2, 50), ("120", 120, 120), ("2 até 5", 2, 5), ("3:4", 3, 4), ("10-900", 10, 209)],
)
def test_intervalos_aceitos_com_no_maximo_200_linhas(base, pedido, de, ate):
    saida = base.usar(linhas=pedido)

    assert numeros(saida) == list(range(de, ate + 1))
    assert saida["temMais"] == f'Há mais linhas. Para continuar: linhas "{ate + 1}-{ate + 50}".'


@pytest.mark.parametrize("pedido", ["x", "0", "9-2"])
def test_intervalo_que_nao_se_entende_vira_erro(base, pedido):
    assert base.usar(linhas=pedido)["erro"].startswith('Não entendi "linhas"')


@pytest.mark.parametrize("coluna", ["preco base", "B", "base"])
def test_so_as_colunas_pedidas_por_nome_letra_ou_pedaco(base, coluna):
    saida = base.usar(linhas="2", colunas=[coluna])

    assert saida["linhas"] == [{"linha": 2, "dados": {"Preço base": "2"}}]
    assert base.usar(colunas=["Nome", "xyz"]) == {
        "erro": "Coluna não encontrada: xyz. Colunas da aba: Nome; Preço base."
    }


def test_aba_sem_cabecalho_ignora_o_filtro_de_colunas(base):
    base.ligar(UMA, "Produtos", AbaFalsa("Aba", *([] for _ in range(12)), ["x", "y"]))
    assert base.usar(colunas=["Nome"])["linhas"] == [{"linha": 13, "dados": {"A": "x", "B": "y"}}]


def test_intervalo_sem_dados_e_aba_vazia_avisam(base):
    sem_dados = base.usar(linhas="400-410")
    base.ligar(UMA, "Produtos", AbaFalsa("Vazia"))

    assert sem_dados["aviso"] == (
        "Sem dados nesse intervalo (a última linha com dados lida é a 300)."
    )
    assert base.usar()["aviso"] == "A aba está vazia nesse intervalo."
    assert base.usar()["linhaDoCabecalho"] is None


def test_resultado_grande_diz_onde_parou(base):
    base.ligar(UMA, "Produtos", AbaFalsa("Aba", ["N"], *(["x" * 2_000] * 2 for _ in range(20))))

    saida = base.usar()

    assert saida["linhas"][0]["dados"]["N"] == "x" * 1_500 + "… [+500 caracteres]"
    assert (saida["rowCount"], saida["cortadoNaLinha"]) == (7, 9)
    assert saida["temMais"] == 'Há mais linhas. Para continuar: linhas "9-58".'


def test_linha_alem_do_limite_da_aba_e_lida_direto(base, monkeypatch):
    monkeypatch.setattr(grade, "MAX_CELULAS", 26 * 100)

    saida = base.usar(linhas="250-251")

    assert (numeros(saida), saida["colunas"]) == ([250, 251], ["Nome", "Preço base"])
    assert base.google.faixas == [["'Preços'!A1:Z10", "'Preços'!A250:Z349"]]
    assert "Pode haver mais linhas adiante" in base.usar(linhas="260-300")["temMais"]


def test_fim_vazio_do_que_ja_foi_lido_nao_e_pedido_de_novo(base):
    base.ligar(UMA, "Produtos", AbaFalsa("Aba", ["Nome"], ["A"], total=5_000))
    assert base.usar(linhas="2-60")["temMais"].endswith('linhas "3847-3896".')
    assert "temMais" not in base.usar(linhas="3847-3896")


def test_planilha_e_aba_so_podem_ser_omitidas_quando_ha_uma(base):
    base.ligar(UMA, "Produtos", AbaFalsa("Preços A"), AbaFalsa("Preços B"))

    assert base.usar()["erro"] == 'Informe "aba". Abas da planilha: Preços A; Preços B.'
    assert base.usar(aba="preços")["erro"].startswith('Mais de uma aba combina com "preços".')
    assert base.usar(aba="xyz")["erro"].startswith('Não há aba chamada "xyz".')
    assert base.usar(aba="PRECOS B")["aba"] == "Preços B"
    base.google.planilhas[UMA] = "Nome novo"
    assert base.usar(aba="PRECOS B")["planilha"] == "Produtos"
    base.ligar(OUTRA, "Políticas")
    assert base.usar()["erro"] == 'Informe "planilha". Planilhas ligadas: Produtos; Políticas.'


def test_falha_do_google_vira_mensagem_clara(base):
    base.google.planilhas.clear()

    assert base.usar()["erro"].startswith("Arquivo não encontrado no Google")
