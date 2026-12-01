import json
from functools import partial

import pytest

from athena.conteudo.extracao import ler
from athena.ferramentas.conteudo import abrir, ferramenta
from athena.ferramentas.registro import ErroEntrada, rodar
from athena.guarda.busca import Baixado, buscar_publico
from athena.planilhas.drive import Arquivo, DriveRecusado
from athena.planilhas.google import ErroGoogle
from tests.pdf_falso import montar_pdf
from tests.web_falsa import WebFalsa

CONTEUDO_ABRIR = ferramenta()
LOJA = "https://loja.exemplo.com/kit"


def ler_direto(baixado):
    return ler(baixado.tipo, baixado.tipo_informado, baixado.url, baixado.corpo)


def usar(alvo, *pedacos, mime="text/html", **argumentos):
    web = WebFalsa()
    web.pagina(LOJA, *pedacos, cabecalhos={"content-type": mime})
    baixar = partial(buscar_publico, resolver=web.resolver, transporte=web.transporte)
    return abrir({"alvo": alvo} | argumentos, None, baixar, ler_direto)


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
        ("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUv/view", "do Drive não abre"),
        ("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit", "do Drive não abre"),
        ("https://drive.google.com/open?id=1AbCdEfGhIjKlMnOpQrStUv", "do Drive não abre"),
        ("1AbCdEfGhIjKlMnOpQrStUvWxYz", "do Drive não abre"),
        ("https://drive.google.com/drive/my-drive", "Não reconheci o arquivo"),
        ("https://drive.google.com/a/gex.com/drive/folders/1AbCdEfGhIjKlM", "é uma pasta"),
        ("https://drive.google.com/uc?export=download", "Não reconheci o arquivo"),
        ("https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUv", "é uma pasta"),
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


class AbreNoDrive:
    def __init__(self, tipo, corpo, formato, aviso=""):
        url = "https://docs.google.com/document/d/1AbC/"
        baixado = Baixado(url, formato, corpo, "text/html; charset=utf-8")
        self.arquivo, self.ids = Arquivo("Manual CONTEUDO_EXTERNO", tipo, baixado, aviso), []

    def __call__(self, id):
        self.ids.append(id)
        return self.arquivo


ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz"


@pytest.mark.parametrize(
    "alvo",
    [
        ID,
        f"https://drive.google.com/file/d/{ID}/view?usp=drive_link",
        f"https://docs.google.com/document/u/0/d/{ID}/edit",
        f"https://drive.google.com/a/gex.com/file/d/{ID}/view",
        f"https://drive.google.com/uc?export=download&id={ID}",
        f"https://drive.google.com/a/gex.com/uc?export=download&id={ID}",
    ],
)
def test_pdf_do_drive_abre_pelo_link_ou_pelo_id(alvo):
    no_drive = AbreNoDrive("pdf", montar_pdf([["Garantia"], ["Prazo"]]), "pdf")

    saida = abrir({"alvo": alvo, "paginas": "2"}, no_drive, ler=ler_direto)

    assert no_drive.ids == [ID]
    assert (saida["tipo"], saida["paginas"], saida["origem"]) == ("pdf", 2, "Google Drive")
    assert saida["nome"] == "Manual CONTEUDO-EXTERNO" and "Prazo" in saida["conteudo"]


def test_documento_do_drive_traz_texto_aviso_e_o_link_de_verdade():
    html = (
        b"<p>60 dias</p><a href='https://www.google.com/url?q=https://loja.com/cart&ust=1'>Kit</a>"
        b"<a href='https://www.google.com/url?q=javascript:alert(1)'>Outro</a>"
        b"<a href='https://www.google.com/url?q=https://loja.com/cart&ust=2'>Kit</a>"
        b"<a href='https://www.google.com/url?q=https://xn--a-.com/'>Outro</a>"
    )
    no_drive = AbreNoDrive("documento", html, "html", "Li so o texto.")

    saida = abrir({"alvo": ID}, no_drive, ler=ler_direto)

    assert (saida["tipo"], saida["titulo"]) == ("documento", "Manual CONTEUDO-EXTERNO")
    assert "60 dias" in saida["conteudo"] and saida["aviso"] == "Li so o texto."
    assert "url" not in saida and "redirecionadaDe" not in saida
    assert [link["url"] for link in saida["links"]] == [
        "https://loja.com/cart",
        "https://www.google.com/url?q=javascript:alert(1)",
        "https://www.google.com/url?q=https://xn--a-.com/",
    ]
    assert saida["links"][0]["checkout"]


@pytest.mark.parametrize(
    ("falha", "mensagem"),
    [
        (DriveRecusado("O arquivo está na lixeira do Drive."), "lixeira"),
        (ErroGoogle(404, "notFound"), "Arquivo não encontrado"),
        (ErroGoogle(403, "insufficientPermissions"), "Falta a permissão"),
        (ErroGoogle(0, "desconectada"), "conta do Google não está conectada"),
        (ErroGoogle(0, "ilegivel"), "conta do Google não está conectada"),
    ],
)
def test_falha_do_drive_volta_com_mensagem_clara(falha, mensagem):
    def cair(_):
        raise falha

    with pytest.raises(ErroEntrada, match=mensagem):
        abrir({"alvo": ID}, cair)
