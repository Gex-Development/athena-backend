import pytest

from athena.conteudo import pagina as modulo
from athena.conteudo.links import (
    cortar_fim,
    e_checkout,
    mesma_pagina,
    oferta_da_url,
    oferta_do_texto,
    url_absoluta,
)
from athena.conteudo.pagina import decodificar, ler_texto_simples


@pytest.mark.parametrize(
    ("corpo", "tipo", "esperado"),
    [
        ("ação".encode(), "text/html", "ação"),
        ("ação".encode("latin-1"), "text/html; charset=ISO-8859-1", "ação"),
        ("€".encode("cp1252"), "text/html; charset=latin1", "€"),
        ("€".encode("cp1252"), "text/plain; charset=us-ascii", "€"),
        (b"<meta charset='iso-8859-1'>\xe7", "text/html", "<meta charset='iso-8859-1'>ç"),
        (b"\xef\xbb\xbf<meta charset=latin1>\xc3\xa7", "", "<meta charset=latin1>ç"),
        ("ação".encode(), "text/html; charset=nao-existe", "ação"),
        (b"a\xff\0b", "text/plain; charset=utf-8", "a�b"),
    ],
)
def test_texto_e_lido_no_charset_informado(corpo, tipo, esperado):
    assert decodificar(corpo, tipo) == esperado


def test_texto_simples_vira_blocos_e_links():
    lida = ler_texto_simples("Um  dois\n\n https://a.com/x. (veja https://b.com/cart/1)\n")

    assert lida.blocos == ["Um dois", "https://a.com/x. (veja https://b.com/cart/1)"]
    assert lida.links == [
        {"texto": "", "url": "https://a.com/x", "tipo": "link"},
        {"texto": "", "url": "https://b.com/cart/1", "tipo": "link", "checkout": True},
    ]
    assert not lida.texto_incompleto


def test_texto_simples_tem_teto_com_aviso(monkeypatch):
    assert modulo.MAX_TEXTO == 200_000
    monkeypatch.setattr(modulo, "MAX_TEXTO", 6)

    assert ler_texto_simples("123456").texto_incompleto is False
    cortado = ler_texto_simples("1234\n5678\nfim")
    assert (cortado.blocos, cortado.texto_incompleto) == (["1234", "5"], True)


@pytest.mark.parametrize(
    ("bruta", "esperada"),
    [
        ("https://A.com", "https://a.com/"),
        ("/b?c=1#d", "https://a.com/b?c=1"),
        ("#!/rota", "https://a.com/x#!/rota"),
        ("tel:+1", "tel:+1"),
        ("#topo", None),
        ("", None),
        ("ftp://a.com/", None),
        ("http://[x", None),
        ("https://a.com/" + "x" * 2_000, None),
    ],
)
def test_url_absoluta(bruta, esperada):
    assert url_absoluta(bruta, "https://a.com/x") == esperada


def test_mesma_pagina_ignora_fragmento_e_barra_do_fim():
    assert mesma_pagina("https://a.com/x/#topo", "https://A.com/x")
    assert not mesma_pagina("https://a.com/x", "https://a.com/y")


@pytest.mark.parametrize(
    ("url", "esperada"),
    [("a.com/x.,", "a.com/x"), ("a.com/x)", "a.com/x"), ("a.com/a_(b)", "a.com/a_(b)")],
)
def test_pontuacao_do_texto_nao_entra_na_url(url, esperada):
    assert cortar_fim(url) == esperada


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        ("https://x.buygoods.com/a", True),
        ("https://go.centerpag.com/a", True),
        ("https://a.com/checkout", True),
        ("https://a.com/Order-Form/1", True),
        ("https://a.com/cart", True),
        ("https://a.com/carrinho", True),
        ("https://a.com/comprar", True),
        ("https://a.com/pagamento", True),
        ("https://a.com/payment", True),
        ("https://naobuygoods.com/a", False),
        ("https://a.com/cartao", False),
        ("mailto:a@buygoods.com", False),
        ("http://[x", False),
    ],
)
def test_checkout_e_reconhecido_pelo_dominio_ou_pelo_caminho(url, esperado):
    assert e_checkout(url) is esperado


def test_quantidade_da_oferta():
    assert oferta_do_texto("1 pote, leve 3 x frascos") == "3 FRASCOS"
    assert oferta_do_texto("sem quantidade") is None
    assert oferta_da_url("https://a.com/PP_SDS3UNITS") == "3 UNITS"
    assert oferta_da_url("https://a.com/6-btl") == "6 BOTTLES"
    assert oferta_da_url("https://a.com/") is None
