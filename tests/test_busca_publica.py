import asyncio
import logging
import socket
import ssl
import threading
import traceback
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

    assert (baixado.url, baixado.corpo) == (LOJA, b"corpo")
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


@pytest.mark.parametrize("status", [302, 404, 500])
def test_redirecionamento_e_erro_nao_sao_seguidos_nem_devolvidos(web, status):
    web.pagina(LOJA, b"segredo", status=status, cabecalhos={"location": "http://127.0.0.1/"})

    assert codigo_da_falha(web, LOJA) == "status"
    assert len(web.pedidos) == 1


def test_corpo_grande_ou_comprimido_e_recusado(web, monkeypatch):
    assert (busca.PRAZO, busca.MAX_CORPO) == (15, 25 * 1024 * 1024)
    monkeypatch.setattr(busca, "MAX_CORPO", 4)
    web.pagina(LOJA, b"1234")
    web.pagina("https://grande.exemplo.com/", b"123", b"45")
    web.pagina("https://gzip.exemplo.com/", b"1", cabecalhos={"content-encoding": "GZIP"})

    assert buscar(web, LOJA).corpo == b"1234"
    assert codigo_da_falha(web, "https://grande.exemplo.com/") == "grande"
    assert codigo_da_falha(web, "https://gzip.exemplo.com/") == "compressao"
