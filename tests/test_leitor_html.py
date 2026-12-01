import pytest

from athena.conteudo import leitor_html
from athena.conteudo.leitor_html import ler_html

BASE = "https://loja.exemplo.com/kit/"


def test_titulo_descricao_e_texto_em_blocos():
    pagina = ler_html("""<head><title> Kit &amp; Cia
        </title><meta name="description" content="Frete  grátis"></head>
        <body>Solto<h2>Garantia</h2><p>60 <b>dias</b></p><p>60 <b>dias</b></p>
        <ul><li>Um</li><li>Dois</li></ul>
        <table><tr><td>A</td><td>B</td><td></td></tr></table>
        <script>var x = "<p>não</p>";</script><style>p{}</style><noscript>não</noscript>
        <style />p{}</style><script src=a />var x;</script><svg /><p>Fim</p>
        <svg><text>não</text><path /></svg><template><p>não</p></template><textarea>não</textarea>
        <!-- não --></body>""")

    assert (pagina.titulo, pagina.descricao) == ("Kit & Cia", "Frete grátis")
    assert pagina.blocos == ["Solto", "## Garantia", "60 dias", "- Um", "- Dois", "A | B", "Fim"]
    assert not pagina.texto_incompleto


def test_sem_title_o_titulo_e_o_social():
    html = "<meta property='og:title' content='Kit'><meta property='og:description' content='D'>"
    pagina = ler_html(html)

    assert (pagina.titulo, pagina.descricao, pagina.blocos) == ("Kit", "D", [])


def test_texto_da_pagina_tem_teto_com_aviso(monkeypatch):
    monkeypatch.setattr(leitor_html, "MAX_TEXTO", 8)

    assert ler_html("<p>12345678</p>").texto_incompleto is False
    cortada = ler_html("<p>1234</p><p>56789</p><p>fim</p>")
    assert (cortada.blocos, cortada.texto_incompleto) == (["1234", "567"], True)


@pytest.mark.parametrize(
    ("html", "esperado"),
    [
        ("<div id='root'></div>", True),
        ("<noscript>ligue o JavaScript</noscript>", True),
        ("<script src='a'></script>" * 3, True),
        ("<script src='a'></script>" * 2, False),
        ("<div id='root'>" + "texto " * 60 + "</div>", False),
    ],
)
def test_pouco_texto_com_cara_de_aplicativo_e_avisado(html, esperado):
    assert ler_html(html).montada_por_js is esperado
