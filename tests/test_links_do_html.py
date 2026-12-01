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
        ("<a href='/x'><img alt='Foto'></a>", link("Foto", "https://loja.exemplo.com/x")),
        ("<a href='/x' aria-label='R'></a>", link("R", "https://loja.exemplo.com/x")),
        ("<a href='/x' title='T'></a>", link("T", "https://loja.exemplo.com/x")),
        ("<a href='/x' />X</a>", link("X", "https://loja.exemplo.com/x")),
        ("<base href='/b/'><a href='c'>C</a>", link("C", "https://loja.exemplo.com/b/c")),
        (
            "<meta http-equiv=refresh content='0; url=/novo'>",
            link("Redirecionamento automático da página", "https://loja.exemplo.com/novo"),
        ),
        ("<iframe src=v title=T></iframe>", link("Conteúdo incorporado: T", f"{BASE}v")),
    ],
)
def test_links_da_pagina(html, esperado):
    assert ler_html(html, BASE).links == [esperado]


@pytest.mark.parametrize("href", ["#topo", "javascript:void(0)", "", "http://[x", "x" * 2_001])
def test_destino_que_nao_abre_fica_de_fora(href):
    assert ler_html(f"<a href='{href}'>X</a>", BASE).links == []


def test_mesmo_destino_vira_um_link_com_os_textos_juntos():
    html = "".join(f"<a href='/x'>{texto}</a>" for texto in "ABACD")

    assert ler_html(html, BASE).links == [link("A / B / C", "https://loja.exemplo.com/x")]


def test_lista_de_links_tem_teto(monkeypatch):
    assert leitor_html.MAX_LINKS == 400
    monkeypatch.setattr(leitor_html, "MAX_LINKS", 2)
    pagina = ler_html("".join(f"<a href='/{n}'>N</a>" for n in range(3)), BASE)

    assert (len(pagina.links), pagina.links_cortados) == (2, True)
