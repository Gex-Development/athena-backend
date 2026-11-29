import asyncio

import httpcore
import httpx
import pytest

from athena.guarda import busca, download
from tests.web_falsa import WebFalsa

URL = "https://loja.exemplo.com/arquivo"
PDF = b" " * 1_019 + b"%PDF-" + b"a" * 2_000


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(download, "MAX_TEXTO", 4_000)
    monkeypatch.setattr(download, "MAX_PDF", 8_000)
    return WebFalsa()


def publicar(web, *pedacos, tipo="text/html", **cabecalhos):
    nomes = {nome.replace("_", "-"): valor for nome, valor in cabecalhos.items()}
    web.lidos = 0
    web.pagina(URL, *pedacos, cabecalhos={"content-type": tipo} | nomes)


def buscar(web, **opcoes):
    return busca.buscar_publico(URL, resolver=web.resolver, transporte=web.transporte, **opcoes)


def falha(web, **opcoes):
    with pytest.raises(busca.BuscaFalhou) as recusa:
        buscar(web, **opcoes)
    return recusa.value


@pytest.mark.parametrize(
    ("tipo", "limite"),
    [("text/html", 5), ("text/plain", 5), ("application/pdf", 25), ("binary/octet-stream", 25)],
)
def test_limite_de_cada_tipo_e_o_que_o_tamanho_declarado_confere_sem_baixar(tipo, limite):
    web, teto = WebFalsa(), limite * 1024 * 1024
    publicar(web, PDF, tipo=tipo, content_length=str(teto))
    assert buscar(web).corpo == PDF

    publicar(web, PDF, tipo=tipo, content_length=str(teto + 1))
    recusa = falha(web)
    assert (recusa.codigo, web.lidos) == ("grande", 0)
    assert f"limite de {limite} MB" in str(recusa)


@pytest.mark.parametrize(
    ("tamanho", "resultado"),
    [("2", b"ok"), ("1", b"o"), ("2, 2", b"ok"), ("9" * 18, "grande"), ("3", "inacessivel")]
    + [(ruim, "inacessivel") for ruim in ("", "-1", "abc", "1, 2", "٩", "9" * 19, "0" * 20 + "2")],
)
def test_tamanho_declarado_com_o_cliente_http_real(web, tamanho, resultado):
    inicio = f"HTTP/1.1 200 OK\r\ncontent-type: text/html\r\ncontent-length: {tamanho}\r\n\r\n"
    rede = httpcore.AsyncMockBackend([f"{inicio}ok".encode()])
    web.pagina(URL)
    web.transporte = httpx.AsyncHTTPTransport(trust_env=False)
    web.transporte._pool = httpcore.AsyncConnectionPool(network_backend=rede)

    assert (buscar(web).corpo if isinstance(resultado, bytes) else falha(web).codigo) == resultado


@pytest.mark.parametrize("tipo", ["application/pdf", "application/octet-stream"])
def test_pdf_passa_no_teto_exato_e_para_no_byte_seguinte(web, tipo):
    publicar(web, b"%PDF-", b"a" * 7_995, tipo=tipo)
    assert len(buscar(web).corpo) == 8_000

    publicar(web, b"%PDF-", b"a" * 7_996, b"resto", tipo=tipo, content_length="9" * 19)
    assert (falha(web).codigo, web.lidos) == ("grande", 2)


@pytest.mark.parametrize("codificacao", ["GZIP", "br", "gzip, gzip"])
def test_corpo_comprimido_e_recusado_sem_baixar(web, codificacao):
    publicar(web, b"x", content_encoding=codificacao)

    assert (falha(web).codigo, web.lidos) == ("compressao", 0)


@pytest.mark.parametrize(
    ("informado", "tipo"),
    [
        ("text/html; charset=utf-8", "html"),
        (" Application/XHTML+XML ", "html"),
        ("text/plain", "texto"),
        ("text/markdown", "texto"),
        ("application/pdf", "pdf"),
        ("application/x-pdf", "pdf"),
    ],
)
def test_tipo_vem_do_cabecalho(web, informado, tipo):
    publicar(web, b"x", tipo=informado)

    baixado = buscar(web)

    assert (baixado.tipo, baixado.tipo_informado, baixado.corpo) == (tipo, informado, b"x")
    assert informado not in repr(baixado)


@pytest.mark.parametrize(
    "tipo", ["image/png", "application/json", "text/html; a=b, image/png", "a/segredo", "segredo"]
)
def test_outro_tipo_e_recusado_sem_baixar_e_sem_repetir_o_texto_do_site(web, tipo):
    publicar(web, b"x", tipo=tipo)

    recusa = falha(web)

    assert (recusa.codigo, web.lidos) == ("tipo", 0)
    assert str(recusa) == "Tipo de conteúdo não suportado: a Athena lê páginas HTML, texto e PDF."


@pytest.mark.parametrize(
    ("outro", "aceito"), [("text/html; charset=utf-8", True), ("application/xhtml+xml", False)]
)
def test_tipo_repetido_so_passa_se_for_o_mesmo(web, outro, aceito):
    tipos = [("content-type", "text/html"), ("content-type", outro)]
    web.pagina(URL, b"x", cabecalhos=tipos)

    assert (buscar(web).tipo if aceito else falha(web).codigo) == ("html" if aceito else "tipo")


@pytest.mark.parametrize("tipo", [None, "", "application/octet-stream; x=1"])
def test_sem_tipo_so_serve_pdf_e_o_resto_para_no_comeco(web, tipo):
    def responder(*pedacos):
        publicar(web, *pedacos, tipo=tipo or "")
        if tipo is None:
            del web.sites[URL].headers["content-type"]

    responder(PDF[:1_021], PDF[1_021:])
    assert (buscar(web).tipo, web.lidos) == ("pdf", 2)

    for lidos, *pedacos in (1, b"MZ"), (0,), (1, b"a" * 1_024, PDF), (2, b"a" * 1_020, b"%PDF-"):
        responder(*pedacos)
        assert (falha(web).codigo, web.lidos) == ("tipo", lidos)


def test_corpo_que_pinga_devagar_e_cortado_no_prazo_total(web):
    publicar(web, *[lambda: asyncio.sleep(0.05, b"a")] * 100)

    assert falha(web, prazo=0.3).codigo == "prazo"
    assert 0 < web.lidos < 20
