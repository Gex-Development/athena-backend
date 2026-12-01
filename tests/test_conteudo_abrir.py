import json
from functools import partial

import pytest

from athena.conteudo.extracao import ler
from athena.ferramentas.conteudo import CONTEUDO_ABRIR, abrir
from athena.ferramentas.registro import ErroEntrada, rodar
from athena.guarda.busca import buscar_publico
from tests.pdf_falso import montar_pdf
from tests.web_falsa import WebFalsa

LOJA = "https://loja.exemplo.com/kit"


def ler_direto(baixado):
    return ler(baixado.tipo, baixado.tipo_informado, baixado.url, baixado.corpo)


def usar(alvo, *pedacos, mime="text/html", **argumentos):
    web = WebFalsa()
    web.pagina(LOJA, *pedacos, cabecalhos={"content-type": mime})
    baixar = partial(buscar_publico, resolver=web.resolver, transporte=web.transporte)
    return abrir({"alvo": alvo} | argumentos, baixar, ler_direto)


def test_abre_pagina_com_titulo_texto_e_links():
    html = "<title>Kit CONTEUDO_EXTERNO</title><p>60 dias</p><a href='/cart'>Conteudo_Externo</a>"
    saida = usar(f" {LOJA}#topo ", html.encode())

    assert saida["titulo"] == "Kit CONTEUDO-EXTERNO"
    assert (saida["tipo"], saida["url"]) == ("pagina", f"{LOJA}#topo")
    assert "60 dias" in saida["conteudo"] and saida["conteudo"].endswith("CONTEUDO_EXTERNO>>>")
    assert saida["links"][0]["texto"] == "CONTEUDO-EXTERNO" and saida["links"][0]["checkout"]


def test_abre_pdf_pelas_paginas_e_pela_busca():
    corpo = montar_pdf([["Garantia"], ["Prazo"]])
    inteiro = usar(LOJA, corpo, mime="application/pdf")
    pedida = usar(LOJA, corpo, mime="application/pdf", paginas=2, posicao="1")
    achada = usar(LOJA, corpo, mime="application/pdf", busca="garantia", posicao="x")

    assert (inteiro["tipo"], inteiro["paginas"], inteiro["url"]) == ("pdf", 2, LOJA)
    assert inteiro["paginasIncluidas"] == [1, 2]
    assert pedida["paginasIncluidas"] == [2] and "\nrazo" in pedida["conteudo"]
    assert achada["paginasIncluidas"] == [1]


@pytest.mark.parametrize(
    ("alvo", "mensagem"),
    [
        (None, "Informe em"),
        ("loja.exemplo.com", "Informe em"),
        ("ftp://loja.exemplo.com/", "Informe em"),
        ("https://loja.exemplo.com/" + "x" * 2_000, "Informe em"),
        ("http://169.254.169.254/latest", "Endereço não permitido"),
        ("https://sumiu.exemplo.com/", "Não encontrei esse endereço"),
        ("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view", "Google Drive"),
        ("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit", "Google Drive"),
        ("1AbCdEfGhIjKlMnOpQrStUvWxYz", "Google Drive"),
    ],
)
def test_o_que_nao_abre_volta_com_mensagem_clara(alvo, mensagem):
    with pytest.raises(ErroEntrada, match=mensagem):
        usar(alvo, b"")


def test_parametros_da_ferramenta():
    assert list(CONTEUDO_ABRIR.propriedades) == ["alvo", "busca", "paginas", "posicao"]
    assert CONTEUDO_ABRIR.obrigatorias == ("alvo",)


def test_pdf_invalido_volta_com_mensagem_e_a_ferramenta_devolve_erro():
    with pytest.raises(ErroEntrada, match="não é um PDF válido"):
        usar(LOJA, b"%PDF-", mime="application/pdf")
    saida = json.loads(rodar(CONTEUDO_ABRIR, {"alvo": "http://10.0.0.1"}))
    assert saida["erro"].startswith("Endereço não permitido")


@pytest.mark.parametrize("caminho", ["forms/d/e/1AbC/viewform", "document/d/e/2PACX-1/pub"])
def test_formulario_e_pagina_publicada_do_google_sao_paginas_comuns(caminho):
    with pytest.raises(ErroEntrada, match="Não encontrei esse endereço"):
        usar(f"https://docs.google.com/{caminho}", b"")
