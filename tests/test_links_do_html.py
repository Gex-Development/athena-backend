import pytest

from athena.conteudo import leitor_html
from athena.conteudo.leitor_html import ler_html

BASE = "https://loja.exemplo.com/kit/"


def link(texto, url, tipo="link", **marcas):
    return {"texto": texto, "url": url, "tipo": tipo} | marcas


@pytest.mark.parametrize(
    ("html", "esperado"),
    [
        ("<a href='../faq#topo'>Dúvidas</a>", link("Dúvidas", "https://loja.exemplo.com/faq")),
        ("<a href='#/rota'>R</a>", link("R", f"{BASE}#/rota")),
        ("<a href='mailto:a@b.co'>E</a>", link("E", "mailto:a@b.co")),
        ("<a href='/x' class='btn-cta'>X</a>", link("X", "https://loja.exemplo.com/x", "botao")),
        ("<a href='/x'><button>X</button></a>", link("X", "https://loja.exemplo.com/x", "botao")),
        ("<a href='/x'><img alt='Foto'></a>", link("Foto", "https://loja.exemplo.com/x")),
        ("<a href='/x' aria-label='R'></a>", link("R", "https://loja.exemplo.com/x")),
        ("<a href='/x' title='T'></a>", link("T", "https://loja.exemplo.com/x")),
        ("<a href='/x' />X</a>", link("X", "https://loja.exemplo.com/x")),
        ("<a href='#' data-href='y'>Y</a>", link("Y", f"{BASE}y", "botao")),
        ("<a onclick=\"location.href='y'\">Y</a>", link("Y", f"{BASE}y", "botao")),
        ("<a hidden href='y'>Y</a>", link("Y", f"{BASE}y", oculto=True)),
        ("<button hidden data-href='y'>Y</button>", link("Y", f"{BASE}y", "botao", oculto=True)),
        ("<div hidden data-href='y'>Y</div>", link("Y", f"{BASE}y", "botao", oculto=True)),
        ("<button data-href='y'>Y</button>", link("Y", f"{BASE}y", "botao")),
        ("<button data-url='y'>Y</button>", link("Y", f"{BASE}y", "botao")),
        ("<button formaction='y'>Y</button>", link("Y", f"{BASE}y", "botao")),
        ("<div data-link='y' title='Y' />Z", link("Y", f"{BASE}y", "botao")),
        ("<div hidden /><a href='/x'>X</a>", link("X", "https://loja.exemplo.com/x")),
        (
            "<input type=button value=Y onclick=\"window.open('y')\">",
            link("Y", f"{BASE}y", "botao"),
        ),
        (
            "<div onclick=\"location.href='y'\"><div>Y</div></div>",
            link("Y", f"{BASE}y", "botao"),
        ),
        (
            "<form action='/ir'><input type=submit value=Ir></form>",
            link("Ir", "https://loja.exemplo.com/ir", "formulario"),
        ),
        (
            "<meta http-equiv=refresh content='0; url=/novo'>",
            link("Redirecionamento automático da página", "https://loja.exemplo.com/novo"),
        ),
        ("<iframe src=v title=T></iframe>", link("Conteúdo incorporado: T", f"{BASE}v")),
        ("<base href='/b/'><a href='c'>C</a>", link("C", "https://loja.exemplo.com/b/c")),
    ],
)
def test_links_e_botoes_da_pagina(html, esperado):
    assert ler_html(html, BASE).links == [esperado]


@pytest.mark.parametrize("href", ["#topo", "javascript:void(0)", "", "http://[x", "x" * 2_001])
def test_destino_que_nao_abre_fica_de_fora(href):
    assert ler_html(f"<a href='{href}'>X</a>", BASE).links == []


def test_mesmo_destino_vira_um_link_com_os_textos_juntos_e_visivel_vence():
    html = "<div hidden><a href='/x'>A</a></div><a href='/x' role=button>B</a>"
    html += "".join(f"<a href='/x'>{texto}</a>" for texto in "ACD")

    assert ler_html(html, BASE).links == [link("A / B / C", "https://loja.exemplo.com/x", "botao")]


@pytest.mark.parametrize(
    "atributo",
    ["hidden", "aria-hidden=true", "style='display: none'", "class='x d-none'"],
)
def test_link_em_elemento_escondido_e_marcado(atributo):
    html = f"<div {atributo}><div>a</div><a href='/x'>X</a></div><a href='/y'>Y</a>"

    assert [lido.get("oculto") for lido in ler_html(html, BASE).links] == [True, None]


def test_checkout_leva_a_oferta_que_vem_antes_do_botao():
    html = """<p>3 bottles</p><a href='https://x.buygoods.com/1'>BUY</a>
        <p>6 potes</p><a href='/checkout/2'>BUY</a><a href='/cart/6btls'>BUY</a>
        <script>go("https:\\/\\/pay.pagamerican.app/z\\u0026a=1"); ver("https://exemplo.com/");
        </script><script src="https://buygoods.com/a"></script>"""
    achados = ler_html(html, BASE).links

    assert [lido.get("oferta") for lido in achados] == ["3 BOTTLES", "6 POTES", "6 BOTTLES", None]
    assert all(lido["checkout"] for lido in achados)
    assert achados[3]["url"] == "https://pay.pagamerican.app/z&a=1"
    assert achados[3]["origem"] == "script"
    partida = "<p>1<b>2</b> bottles <a href='https://buygoods.com/x'>BUY</a>"
    assert ler_html(partida, BASE).links[0]["oferta"] == "12 BOTTLES"


def test_quantidade_de_um_checkout_nao_vaza_para_o_seguinte():
    html = """<p>2 bottles <a href='https://buygoods.com/p'>BUY</a></p>
        <p><a href='https://buygoods.com/p?c=PP_6UNITS'>BUY</a></p>
        <div><a href='/checkout/3'>BUY 3 jars</a></div><a href='/cart'>Cart</a>
        <table><tr><td>4</td><td>bottles <a href='/cart/x'>BUY</a></td></tr></table>"""
    ofertas = [lido.get("oferta") for lido in ler_html(html, BASE).links]

    assert ofertas == ["2 BOTTLES", "6 UNITS", "3 JARS", None, None]


def test_botao_sem_destino_no_html_e_listado():
    html = "<button type=button>Abrir</button><button type=button>Abrir</button><a name=x>N</a>"
    pagina = ler_html(html, BASE)

    assert (pagina.botoes_sem_link, pagina.links) == (["Abrir"], [])


def test_lista_de_links_tem_teto(monkeypatch):
    assert leitor_html.MAX_LINKS == 400
    monkeypatch.setattr(leitor_html, "MAX_LINKS", 2)
    pagina = ler_html("".join(f"<a href='/{n}'>N</a>" for n in range(3)), BASE)

    assert (len(pagina.links), pagina.links_cortados) == (2, True)
