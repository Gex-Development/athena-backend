import asyncio
import logging
import socket
import ssl
import threading
import traceback
from unittest.mock import AsyncMock, Mock

import anyio
import httpx
import pytest
from anyio.abc import SocketAttribute
from anyio.streams.tls import TLSStream
from dns import asyncresolver

from athena.guarda import busca, download
from athena.guarda.enderecos import EnderecoRecusado
from tests.web_falsa import IP_PUBLICO, WebFalsa

IPV6_PUBLICO = "2606:4700::1111"
LOJA = "https://loja.exemplo.com/?token=segredo"
DESTINO = "http://destino.exemplo.com/"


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

    assert (baixado.url, baixado.corpo) == (LOJA, b"corpo")
    web.resolver.assert_called_once_with("loja.exemplo.com")
    [pedido] = web.pedidos
    assert (pedido.url.host, pedido.headers["host"]) == (IP_PUBLICO, "loja.exemplo.com")
    assert pedido.extensions["sni_hostname"] == "loja.exemplo.com"
    assert pedido.headers["accept-encoding"] == "identity"
    assert not {"cookie", "authorization"} & set(pedido.headers)
    assert "segredo" not in caplog.text + repr(baixado)


@pytest.mark.parametrize(
    ("falha", "codigo"),
    [(ssl.SSLError, "inacessivel"), (ssl.SSLCertVerificationError, "certificado")],
)
def test_conexao_real_ignora_proxy_e_confere_o_certificado_do_nome(web, monkeypatch, falha, codigo):
    vistos = []

    async def conectar(remote_host, remote_port, **_):
        vistos.append((remote_host, remote_port))
        return httpx.AsyncByteStream()

    async def cifrar(_, *, ssl_context, hostname, **__):
        vistos.append((hostname, ssl_context.check_hostname, ssl_context.verify_mode))
        raise falha

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    monkeypatch.setattr(anyio, "connect_tcp", conectar)
    monkeypatch.setattr(TLSStream, "wrap", cifrar)
    web.pagina(LOJA)
    web.transporte = None

    assert codigo_da_falha(web, LOJA) == codigo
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
    [
        (404, "nao_existe"),
        (410, "nao_existe"),
        (401, "sem_acesso"),
        (403, "sem_acesso"),
        (199, "status"),
        (300, "status"),
        (304, "status"),
        (500, "status"),
    ],
)
def test_erro_http_tem_codigo_diz_o_status_e_nao_e_seguido(web, status, codigo):
    web.redireciona(LOJA, DESTINO, status=status)

    with pytest.raises(busca.BuscaFalhou, match=f"HTTP {status}") as falha:
        buscar(web, LOJA)

    assert falha.value.codigo == codigo
    assert len(web.pedidos) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirecionamento_e_um_pedido_novo_preso_ao_ip_do_destino(web, status, caplog):
    web.redireciona(LOJA, "HTTP://Destino.Exemplo.com/#topo", status=status)
    web.sites[LOJA].headers.update({"set-cookie": "a=segredo", "content-encoding": "gzip"})
    web.pagina(DESTINO, b"ok", ips=["1.1.1.1"])

    with caplog.at_level(logging.INFO):
        baixado = buscar(web, LOJA)

    assert (baixado.url, baixado.corpo, web.lidos) == (DESTINO, b"ok", 1)
    pedido = web.pedidos[1]
    assert [p.url.host for p in web.pedidos] == [IP_PUBLICO, "1.1.1.1"]
    assert (pedido.method, pedido.headers["host"]) == ("GET", "destino.exemplo.com")
    assert pedido.extensions["sni_hostname"] == "destino.exemplo.com"
    assert not {"cookie", "referer", "authorization"} & set(pedido.headers)
    assert "segredo" not in caplog.text


@pytest.mark.parametrize(
    ("destinos", "codigo"),
    [
        (["http://10.0.0.8/admin"], "interno"),
        (["//169.254.169.254/latest"], "interno"),
        (["http://0x7f000001/"], "interno"),
        (["https://intranet/"], "interno"),
        (["https://interno.exemplo.com/"], "interno"),
        (["https://destino.exemplo.com:8080/"], "porta"),
        (["https://ana:segredo@destino.exemplo.com/"], "usuario"),
        (["ftp://destino.exemplo.com/"], "esquema"),
        (["javascript:alert(1)"], "invalido"),
        (["https://["], "invalido"),
        (["/" + "a" * 70_000], "invalido"),
        (["https://sumiu.exemplo.com/"], "dns"),
        ([], "sem_destino"),
        (["  "], "sem_destino"),
        (["/a", "/b"], "sem_destino"),
    ],
)
def test_destino_passa_pelas_mesmas_conferencias_sem_conectar(web, destinos, codigo):
    web.dns["interno.exemplo.com"] = [IP_PUBLICO, "10.0.0.8"]
    web.redireciona(LOJA, *destinos)

    assert codigo_da_falha(web, LOJA) == codigo
    assert len(web.pedidos) == 1


@pytest.mark.parametrize(
    ("destino", "codigo"),
    [
        ("http://10.0.0.8/?chave=segredo", "interno"),
        ("https://destino.exemplo.com:segredo/", "invalido"),
    ],
)
def test_recusa_do_destino_nao_mostra_o_endereco(web, destino, codigo):
    web.redireciona(LOJA, destino)

    with pytest.raises(EnderecoRecusado) as recusa:
        buscar(web, LOJA)

    assert recusa.value.codigo == codigo
    rastro = "".join(traceback.format_exception(recusa.value))
    assert not [trecho for trecho in ("10.0.0.8", "segredo") if trecho in rastro]


def test_cada_salto_abre_a_propria_conexao_mesmo_com_o_ip_repetido(web, monkeypatch):
    destino = "https://destino.exemplo.com/"
    vistos = []
    fluxo = AsyncMock()
    fluxo.receive.side_effect = [
        f"HTTP/1.1 302 Found\r\nlocation: {destino}\r\ncontent-length: 0\r\n\r\n".encode(),
        b"HTTP/1.1 200 OK\r\ncontent-type: text/html\r\ncontent-length: 2\r\n\r\nok",
    ]

    async def conectar(remote_host, remote_port, **_):
        vistos.append((remote_host, remote_port))
        return fluxo

    async def cifrar(_, *, hostname, **__):
        vistos.append(hostname)
        return fluxo

    transportes = Mock(wraps=httpx.AsyncHTTPTransport)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transportes)
    monkeypatch.setattr(anyio, "connect_tcp", conectar)
    monkeypatch.setattr(TLSStream, "wrap", cifrar)
    web.pagina(LOJA)
    web.pagina(destino)
    web.transporte = None

    with socket.socket(type=socket.SOCK_DGRAM) as sem_dados:
        extras = {SocketAttribute.raw_socket: sem_dados}
        fluxo.extra = extras.get
        assert buscar(web, LOJA).corpo == b"ok"

    endereco = (IP_PUBLICO, 443)
    assert vistos == [endereco, "loja.exemplo.com", endereco, "destino.exemplo.com"]
    enviado = b"".join(envio.kwargs["item"] for envio in fluxo.send.await_args_list)
    assert (transportes.call_count, enviado.lower().count(b"connection: close")) == (2, 2)


def test_dns_que_muda_de_resposta_entre_os_saltos_e_conferido_de_novo(web):
    web.redireciona(LOJA, "/outra", "/outra")
    web.resolver = AsyncMock(side_effect=[[IP_PUBLICO], ["127.0.0.1"]])

    assert codigo_da_falha(web, LOJA) == "interno"
    assert len(web.pedidos) == 1


def test_cinco_saltos_passam_e_o_sexto_nao(web):
    base = "https://loja.exemplo.com/r"
    for n in range(5):
        web.redireciona(f"{base}{n}", f"r{n + 1}")
    web.pagina(f"{base}5", b"chegou")

    baixado = buscar(web, f"{base}0")
    assert (baixado.url, baixado.corpo) == (f"{base}5", b"chegou")

    web.redireciona(f"{base}5", "r6")
    web.pagina(f"{base}6", b"longe")
    assert codigo_da_falha(web, f"{base}0") == "saltos"
    assert len(web.pedidos) == 12


def test_prazo_vale_para_a_soma_dos_saltos(web):
    web.redireciona(LOJA, LOJA)
    resposta = web.sites[LOJA]
    web.sites[LOJA] = lambda: asyncio.sleep(0.2, resposta)

    assert codigo_da_falha(web, LOJA, prazo=0.5) == "prazo"


def test_corpo_grande_ou_comprimido_e_recusado(web, monkeypatch):
    assert (busca.PRAZO, download.MAX_PDF) == (15, 25 * 1024 * 1024)
    monkeypatch.setattr(download, "MAX_TEXTO", 4)
    web.pagina(LOJA, b"1234")
    web.pagina("https://grande.exemplo.com/", b"123", b"45")
    web.pagina("https://gzip.exemplo.com/", b"1", cabecalhos={"content-encoding": "GZIP"})

    assert buscar(web, LOJA).corpo == b"1234"
    assert codigo_da_falha(web, "https://grande.exemplo.com/") == "grande"
    assert codigo_da_falha(web, "https://gzip.exemplo.com/") == "compressao"
