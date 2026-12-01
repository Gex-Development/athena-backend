import pytest

from athena.planilhas.links import e_checkout, links_da_celula
from tests.planilhas_falsas import celula


def test_links_da_celula_inteira_do_trecho_do_chip_e_do_texto():
    texto = "🌱 Site e @Manual; (https://a.com/b_(c)). https://A.com/B/ "
    achados = links_da_celula(
        celula(
            texto,
            "https://a.com/inteira#/rota",
            textFormatRuns=[
                {},
                {"startIndex": 3, "format": {"link": {"uri": "https://a.com/site"}}},
                {"startIndex": 7},
            ],
            chipRuns=[
                {"chip": {}},
                {
                    "startIndex": 10,
                    "chip": {"richLinkProperties": {"uri": "https://d.com/x", "mimeType": "pdf"}},
                },
                {"startIndex": 17},
            ],
        ),
        2,
    )

    assert [(link.url, link.texto, link.tipo) for link in achados] == [
        ("https://a.com/inteira#/rota", texto.strip(), ""),
        ("https://a.com/site", "Site", ""),
        ("https://d.com/x", "Manual", "pdf"),
        ("https://a.com/b_(c)", "", ""),
        ("https://A.com/B/", "", ""),
    ]
    assert {link.coluna for link in achados} == {2}


@pytest.mark.parametrize("url", ["#gid=1", "javascript:alert(1)", "ftp://a.com", "http://[", ""])
def test_so_http_e_mailto_viram_link(url):
    assert links_da_celula(celula("x", url), 0) == []
    assert links_da_celula(celula("x", "mailto:a@b.com"), 0)[0].url == "mailto:a@b.com"


def test_o_mesmo_endereco_nao_se_repete_e_o_limite_e_de_20_links():
    repetido = links_da_celula(celula("https://a.com/b/ https://A.com/b#c", "https://a.com/b"), 0)
    muitos = links_da_celula(celula(" ".join(f"https://a.com/{n}" for n in range(30))), 0)

    assert ([link.url for link in repetido], len(muitos)) == (["https://a.com/b"], 20)


@pytest.mark.parametrize(
    ("url", "checkout"),
    [
        ("https://pay.pagamerican.app/x", True),
        ("https://loja.com/Cart/1", True),
        ("https://loja.com/cartao", False),
        ("https://naobuygoods.com", False),
        ("mailto:a@buygoods.com", False),
    ],
)
def test_reconhece_endereco_de_checkout(url, checkout):
    assert e_checkout(url) is checkout
