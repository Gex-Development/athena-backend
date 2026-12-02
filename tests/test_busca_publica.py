import asyncio
import logging
import socket
import ssl
import threading
import traceback
from functools import partial
from unittest.mock import AsyncMock

import anyio
import httpx
import pytest
from anyio.streams.tls import TLSStream
from dns import asyncresolver

from athena.guarda import busca
from athena.guarda.enderecos import EnderecoRecusado
from tests.web_falsa import IP_PUBLICO, WebFalsa

IPV6_PUBLICO = "2606:4700::1111"
LOJA = "https://loja.exemplo.com/?token=segredo"


@pytest.fixture
def web():
    return WebFalsa()


def buscar(web, url, **opcoes):
    return busca.buscar_publico(url, resolver=web.resolver, transporte=web.transporte, **opcoes)


def codigo_da_falha(web, url, **opcoes):
    with pytest.raises((busca.BuscaFalhou, EnderecoRecusado)) as falha:
        buscar(web, url, **opcoes)
    return falha.value.codigo


def test_conexao_vai_para_o_ip_conferido_com_o_nome_original_no_host(web, caplog):
    web.pagina(LOJA, b"cor", b"po")
    web.resolver = AsyncMock(wraps=web.resolver)

    with caplog.at_level(logging.INFO):
        baixado = buscar(web, f"{LOJA}#kit")

    assert (baixado.url, baixado.tipo, baixado.corpo) == (LOJA, "html", b"corpo")
    web.resolver.assert_called_once_with("loja.exemplo.com")
    [pedido] = web.pedidos
    assert (pedido.url.host, pedido.headers["host"]) == (IP_PUBLICO, "loja.exemplo.com")
    assert pedido.extensions["sni_hostname"] == "loja.exemplo.com"
    assert pedido.headers["accept-encoding"] == "identity"
    assert not {"cookie", "authorization"} & set(pedido.headers)
    assert "segredo" not in caplog.text + repr(baixado)


def test_conexao_real_ignora_proxy_e_confere_o_certificado_do_nome(web, monkeypatch):
    vistos = []

    async def conectar(remote_host, remote_port, **_):
        vistos.append((remote_host, remote_port))
        return httpx.AsyncByteStream()

    async def cifrar(_, *, ssl_context, hostname, **__):
        vistos.append((hostname, ssl_context.check_hostname, ssl_context.verify_mode))
        raise ssl.SSLError

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setattr(anyio, "connect_tcp", conectar)
    monkeypatch.setattr(TLSStream, "wrap", cifrar)
    web.pagina(LOJA)
    web.transporte = None

    assert codigo_da_falha(web, LOJA) == "inacessivel"
    assert vistos == [(IP_PUBLICO, 443), ("loja.exemplo.com", True, ssl.CERT_REQUIRED)]


@pytest.mark.parametrize(
    "ip", ["10.1.2.3", "fd12:3456::1", "fe80::1%eth0", "::ffff:169.254.169.254", "nao-e-ip"]
)
def test_nome_com_algum_ip_interno_e_recusado_sem_conectar(web, ip):
    web.pagina(LOJA, ips=[IP_PUBLICO, ip])

    assert codigo_da_falha(web, LOJA) == "interno"
    assert web.pedidos == []


@pytest.mark.parametrize("ips", [[IPV6_PUBLICO, IP_PUBLICO], [IP_PUBLICO], [IPV6_PUBLICO]])
def test_ipv4_tem_preferencia(web, ips):
    web.pagina(LOJA, ips=ips)

    buscar(web, LOJA)

    assert web.pedidos[0].url.host == ips[-1]


@pytest.mark.parametrize("host", ["8.8.8.8", f"[{IPV6_PUBLICO}]"])
def test_ip_escrito_na_url_nao_passa_pelo_dns_nem_manda_nome_no_certificado(web, host):
    web.pagina(f"https://{host}/", b"ok", ips=[])

    assert buscar(web, f"https://{host}/").corpo == b"ok"
    assert web.pedidos[0].headers["host"] == host
    assert "sni_hostname" not in web.pedidos[0].extensions


def test_url_recusada_e_nome_que_nao_existe_avisam_sem_pedir(web):
    web.pagina(LOJA, ips=[])

    assert codigo_da_falha(web, "https://loja.exemplo.com:8080/") == "porta"
    assert codigo_da_falha(web, LOJA) == "dns"
    assert codigo_da_falha(web, "https://sumiu.exemplo.com/") == "dns"
    assert web.pedidos == []


def test_site_lento_e_cortado_no_prazo_total(web):
    web.pagina(LOJA)
    web.sites[LOJA] = lambda: asyncio.sleep(30)

    assert codigo_da_falha(web, LOJA, prazo=0.05) == "prazo"


def test_prazo_soma_os_saltos(web):
    for n in range(4):
        redirecionar(web, f"https://loja.exemplo.com/{n}", f"/{n + 1}")
        resposta = web.sites[f"https://loja.exemplo.com/{n}"]
        web.sites[f"https://loja.exemplo.com/{n}"] = partial(asyncio.sleep, 0.2, resposta)
    web.pagina("https://loja.exemplo.com/4", b"fim")

    assert buscar(web, "https://loja.exemplo.com/0", prazo=10).corpo == b"fim"
    assert codigo_da_falha(web, "https://loja.exemplo.com/0", prazo=0.5) == "prazo"


def test_dns_que_nao_responde_e_abandonado_sem_deixar_thread_presa(web, monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as mudo:
        mudo.bind(("127.0.0.1", 0))
        resolvedor = asyncresolver.Resolver(configure=False)
        resolvedor.nameservers, resolvedor.port = ["127.0.0.1"], mudo.getsockname()[1]
        monkeypatch.setattr(asyncresolver, "default_resolver", resolvedor)
        web.resolver, antes = busca.resolver_no_dns, threading.active_count()

        assert [codigo_da_falha(web, LOJA, prazo=0.02) for _ in range(40)] == ["prazo"] * 40
    assert threading.active_count() == antes


@pytest.mark.parametrize("tipo", [httpx.ReadError, httpx.InvalidURL, ssl.SSLError, OSError])
def test_falha_de_rede_nao_mostra_a_url(web, tipo):
    web.pagina(LOJA)
    web.sites[LOJA] = AsyncMock(side_effect=tipo(LOJA))

    with pytest.raises(busca.BuscaFalhou) as falha:
        buscar(web, LOJA)

    assert falha.value.codigo == "inacessivel"
    assert "segredo" not in "".join(traceback.format_exception(falha.value))


@pytest.mark.parametrize(
    ("status", "codigo"),
    [(404, "nao_existe"), (410, "nao_existe"), (401, "sem_acesso"), (403, "sem_acesso")]
    + [(304, "status"), (500, "status")],
)
def test_erro_do_site_nao_e_lido_nem_devolvido(web, status, codigo):
    web.pagina(LOJA, b"segredo", status=status)

    with pytest.raises(busca.BuscaFalhou) as falha:
        buscar(web, LOJA)

    assert (falha.value.codigo, web.lidos[LOJA]) == (codigo, [])
    assert f"erro {status}" in str(falha.value) and "segredo" not in str(falha.value)


def redirecionar(web, url, destino, status=302):
    web.pagina(url, b"segredo", status=status, cabecalhos={"location": destino})


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirecionamento_publico_e_seguido_ate_o_fim(web, status):
    redirecionar(web, LOJA, "/entrada#topo", status)
    redirecionar(web, "https://loja.exemplo.com/entrada", "http://outra.exemplo.com/", status)
    web.pagina("http://outra.exemplo.com/", b"fim", ips=["8.8.8.8"])

    baixado = buscar(web, LOJA)

    assert (baixado.url, baixado.corpo) == ("http://outra.exemplo.com/", b"fim")
    assert not web.transporte.fechado
    assert [p.url.host for p in web.pedidos] == [IP_PUBLICO, IP_PUBLICO, "8.8.8.8"]


def test_redirecionamento_relativo_abre_o_documento_com_as_barras_duplas(web):
    redirecionar(web, "https://loja.exemplo.com/guias/inicio", "arquivos//manual.pdf")
    web.pagina("https://loja.exemplo.com/guias/arquivos//manual.pdf", b"certo")
    web.pagina("https://loja.exemplo.com/guias/arquivos/manual.pdf", b"errado")

    baixado = buscar(web, "https://loja.exemplo.com/guias/inicio")

    assert baixado.corpo == b"certo"
    assert baixado.url == "https://loja.exemplo.com/guias/arquivos//manual.pdf"


@pytest.mark.parametrize(
    ("destino", "codigo"),
    [
        ("http://127.0.0.1/", "interno"),
        ("//169.254.169.254/latest", "interno"),
        ("https://interno.exemplo.com/", "interno"),
        ("https://loja.exemplo.com:8443/", "porta"),
        ("https://ana:senha@loja.exemplo.com/", "usuario"),
        ("file:///etc/passwd", "invalido"),
        ("ftp://loja.exemplo.com/", "esquema"),
        ("", "sem_destino"),
        ("  ", "sem_destino"),
        ("#topo", "sem_destino"),
        (" #topo", "sem_destino"),
    ],
)
def test_todo_salto_passa_pelas_mesmas_conferencias(web, destino, codigo):
    redirecionar(web, LOJA, "/segunda")
    redirecionar(web, "https://loja.exemplo.com/segunda", destino)
    web.dns["interno.exemplo.com"] = ["10.0.0.8"]

    assert codigo_da_falha(web, LOJA) == codigo
    assert len(web.pedidos) == 2


@pytest.mark.parametrize(("saltos", "seguiu"), [(5, True), (6, False)])
def test_segue_ate_cinco_saltos(web, saltos, seguiu):
    for n in range(saltos):
        redirecionar(web, f"https://loja.exemplo.com/{n}", f"/{n + 1}")
    web.pagina(f"https://loja.exemplo.com/{saltos}", b"fim")

    if seguiu:
        assert buscar(web, "https://loja.exemplo.com/0").corpo == b"fim"
    else:
        assert codigo_da_falha(web, "https://loja.exemplo.com/0") == "saltos"


@pytest.mark.parametrize(
    ("mime", "corpo", "tipo"),
    [
        ("Text/HTML; charset=utf-8", b"x", "html"),
        ("application/xhtml+xml", b"x", "html"),
        ("text/plain", b"x", "texto"),
        ("text/markdown", b"x", "texto"),
        ("application/pdf", b"x", "pdf"),
        ("application/x-pdf", b"x", "pdf"),
        ("application/octet-stream", b"\n%PDF-1.7", "pdf"),
        ("binary/octet-stream", b"%PDF-1.7", "pdf"),
        ("", b"%PDF-1.7", "pdf"),
        ("application/octet-stream", b"PK", None),
        ("", b"<html>", None),
        ("image/png", b"%PDF-1.7", None),
        ("application/json", b"{}", None),
    ],
)
def test_so_aceita_html_texto_e_pdf(web, mime, corpo, tipo):
    web.pagina(LOJA, corpo, cabecalhos={"content-type": mime})

    if tipo:
        baixado = buscar(web, LOJA)
        assert (baixado.tipo, baixado.tipo_informado) == (tipo, mime)
    else:
        assert codigo_da_falha(web, LOJA) == "tipo"


@pytest.fixture
def site_de_verdade(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as servidor:
        conectar_de_verdade = anyio.connect_tcp

        async def conectar(remote_host, remote_port, **opcoes):
            assert (remote_host, remote_port) == (IP_PUBLICO, 80)
            return await conectar_de_verdade(*servidor.getsockname(), **opcoes)

        def responder(resposta):
            with servidor.accept()[0] as conexao:
                conexao.recv(65_536)
                conexao.sendall(resposta)

        def ligar(resposta):
            monkeypatch.setattr(anyio, "connect_tcp", conectar)
            threading.Thread(target=responder, args=(resposta,), daemon=True).start()

        yield ligar


@pytest.mark.parametrize(
    ("cabecalhos", "corpo", "esperado"),
    [
        (b"Transfer-Encoding: chunked", b"2\r\nok\r\n0\r\n\r\n", b"ok"),
        (b"Content-Length: 2", b"ok", b"ok"),
        (b"Transfer-Encoding: chunked\r\nContent-Length: 10", b"2\r\nok\r\n0\r\n\r\n", None),
        (b"Content-Length: 2\r\ntransfer-encoding: CHUNKED", b"2\r\nok\r\n0\r\n\r\n", None),
        (b"Content-Length: 10", b"ok", None),
    ],
)
def test_tamanho_contraditorio_e_recusado_na_conexao_real(
    web, site_de_verdade, cabecalhos, corpo, esperado
):
    inicio = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
    site_de_verdade(inicio + cabecalhos + b"\r\n\r\n" + corpo)
    web.dns["loja.exemplo.com"], web.transporte = [IP_PUBLICO], None

    if esperado:
        assert buscar(web, "http://loja.exemplo.com/").corpo == esperado
    else:
        assert codigo_da_falha(web, "http://loja.exemplo.com/") == "inacessivel"


@pytest.mark.parametrize("status", [200, 302, 404, 500])
def test_tamanho_contraditorio_e_recusado_sem_ler_o_corpo(web, status):
    cabecalhos = {"transfer-encoding": "chunked", "content-length": "2", "location": "/outra"}
    web.pagina(LOJA, b"segredo", status=status, cabecalhos=cabecalhos)

    assert (codigo_da_falha(web, LOJA), web.lidos[LOJA]) == ("inacessivel", [])


def test_corpo_comprimido_e_recusado(web):
    web.pagina(LOJA, b"1", cabecalhos={"content-encoding": "GZIP"})

    assert codigo_da_falha(web, LOJA) == "compressao"


@pytest.mark.parametrize(("mime", "teto"), [("text/html", 4), ("text/plain", 4), ("", 8)])
def test_corpo_grande_e_cortado_no_teto_do_tipo(web, monkeypatch, mime, teto):
    assert (busca.PRAZO, busca.MAX_PDF, busca.MAX_TEXTO) == (15, 25 * busca.MB, 5 * busca.MB)
    monkeypatch.setattr(busca, "MAX_TEXTO", 4)
    monkeypatch.setattr(busca, "MAX_PDF", 8)
    cabecalhos = {"content-type": mime}
    web.pagina(LOJA, b"%PDF-123"[:teto], cabecalhos=cabecalhos)
    web.pagina("https://grande.exemplo.com/", b"%PDF-123"[:teto], b"4", cabecalhos=cabecalhos)

    assert len(buscar(web, LOJA).corpo) == teto
    assert codigo_da_falha(web, "https://grande.exemplo.com/") == "grande"
