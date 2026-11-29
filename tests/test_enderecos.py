import httpx
import pytest

from athena.guarda.enderecos import EnderecoRecusado, conferir_url, ip_publico

INTERNOS = [
    "http://localhost/",
    "http://LOCALHOST./",
    "http://api.localhost/",
    "http://impressora.local/",
    "http://banco.internal/",
    "http://127.0.0.1/",
    "http://127.1/",
    "http://2130706433/",
    "http://0x7f000001/",
    "http://0/",
    "http://10.0.0.5/",
    "http://172.16.0.1/",
    "http://192.168.1.20/",
    "http://100.64.0.1/",
    "http://169.254.169.254/latest/meta-data",
    "http://168.63.129.16/",
    "http://198.18.0.1/",
    "http://224.0.0.1/",
    "http://[::1]/",
    "http://[::]/",
    "http://[fe80::1]/",
    "http://[fd00:ec2::254]/",
    "http://[::ffff:127.0.0.1]/",
    "http://[::ffff:a9fe:a9fe]/",
    "http://[64:ff9b::a9fe:a9fe]/",
    "http://[::7f00:1]/",
    "http://[2002:7f00:1::]/",
    "http://intranet/",
    "http://home.arpa/",
    "http://localhost.localdomain/",
    "http://[::ffff:0:a9fe:a9fe]/",
]


@pytest.mark.parametrize("url", INTERNOS)
def test_endereco_interno_e_recusado(url):
    with pytest.raises(EnderecoRecusado) as falha:
        conferir_url(url)

    assert falha.value.codigo == "interno"
    assert "páginas públicas" in str(falha.value)


@pytest.mark.parametrize(
    ("url", "codigo"),
    [
        ("", "invalido"),
        ("exemplo.com/pagina", "invalido"),
        ("http://", "invalido"),
        ("http://exemplo_com_sublinhado/", "invalido"),
        ("http://exemplo..com/", "invalido"),
        ("http://exemplo.com:porta/", "invalido"),
        ("https://exemplo.com/" + "é" * 30_000, "invalido"),
        ("https://exemplo.com/?" + "é" * 30_000, "invalido"),
        ("https://xn--0.com/x", "invalido"),
        ("https://xn--a/", "invalido"),
        ("http://xn--/", "invalido"),
        ("https://xn--exemplo-.com", "invalido"),
        ("ftp://exemplo.com/", "esquema"),
        ("file:///etc/passwd", "invalido"),
        ("gopher://exemplo.com/", "esquema"),
        ("https://ana:senha@exemplo.com/", "usuario"),
        ("https://exemplo.com\\@10.0.0.1/", "usuario"),
        ("https://exemplo.com:8080/", "porta"),
        ("http://exemplo.com:443/", "porta"),
    ],
)
def test_url_que_nao_serve_e_recusada(url, codigo):
    with pytest.raises(EnderecoRecusado) as falha:
        conferir_url(url)

    assert falha.value.codigo == codigo


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        (" https://Exemplo.com/a?b=1#fim ", "https://exemplo.com/a?b=1"),
        ("http://exemplo.com:80/", "http://exemplo.com/"),
        ("https://exemplo.com:443/x", "https://exemplo.com/x"),
        ("https://8.8.8.8/", "https://8.8.8.8/"),
        ("https://[2606:4700::1111]/", "https://[2606:4700::1111]/"),
        ("https://coração.com.br/", "https://xn--corao-dra1a.com.br/"),
    ],
)
def test_endereco_publico_e_aceito_sem_fragmento(url, esperado):
    aceita = conferir_url(url)

    assert str(aceita) == esperado
    assert not aceita.fragment


def test_redirecionamento_relativo_usa_a_base_e_interno_e_recusado():
    base = httpx.URL("https://exemplo.com/a/b")

    assert str(conferir_url("../c", base)) == "https://exemplo.com/c"
    with pytest.raises(EnderecoRecusado):
        conferir_url("//127.0.0.1/", base)
    with pytest.raises(EnderecoRecusado):
        conferir_url("file:///etc/passwd", base)
    with pytest.raises(EnderecoRecusado):
        conferir_url("//xn--0.com/", base)


@pytest.mark.parametrize("texto", ["", "abc", "fe80::1%eth0", "256.1.1.1", "203.0.113.7"])
def test_ip_invalido_com_zona_ou_de_exemplo_nao_e_publico(texto):
    assert ip_publico(texto) is False
