import pytest

from athena.redator.identificadores import extrair, identificadores_sem_fonte, sem_identificadores
from athena.redator.leitura import visivel

FONTES = """Conversa 779832, contato ana.teste@exemplo.com, pedidos A2KZ8KVJ e B7QX1234-B001,
rastreio 9534 6168 8861 6309 2229 13, telefone +1 (724) 555-0199, saldo 940055 e 123456,
pedido da loja c4mn5678, envio 1Z999AA10123456784, fax 07700 900123."""
PADROES = "Formulário: https://forms.exemplo.com/s/abc123. Site: exemplo.com."
LINKS_INVENTADOS = """golpe-exemplo.com exemplo.com.golpe.ru exemplo.com-golpe.ru gólpe.xyz
golpe.ru:8080 golpe.ru?a=1 forms.exemplo.com/s/ABC123 exemplo.com.рф exemplo.com-golpe.рф
x.рф/pay golpe.xn--p1ai/pay https://ana.teste@exemplo.com golpe.ru/pay"""
DISFARCES = """_golpe.com_ _www.golpe.ru_ __www.golpe.ru__ WWW.GOLPE.RU golpe.ru/ .golpe.com
@golpe.com site...golpe.com site\u2026golpe.com gol\ufe0fpe.com"""
TRECHOS = "a|1|a.|com.|1 |A1|a-|a@|1(|www.|http://|..a|@a.|com.1.|a-.|1 - "


def novos(texto, fontes=FONTES):
    return identificadores_sem_fonte(texto, fontes, PADROES)


def test_extrai_so_identificador_duro():
    achados = extrair(
        "Conversa #779832, pedido A2KZ8KVJ e B7QX1234-B001, pedido ANVZAHAH, tel. (724) 555-0199, "
        "e-mail Ana.Teste@Exemplo.com, compra em 01/09/2026 de US$ 4.590,00 (16%), CEP 16803."
    )

    assert achados.numeros == {"779832", "16803"}
    assert achados.codigos == {"A2KZ8KVJ", "B7QX1234", "ANVZAHAH"}
    assert achados.cadeias == {"(724) 555-0199"}
    assert achados.emails == {"ana.teste@exemplo.com"}
    assert achados.links == frozenset()


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "Em 2026, 4590 dólares, 60 dias, 100% e o código VIP",
        "Take 1000mg within 45days, e.g. at 5 a.m./p.m., 1.5mg/day. Ok?",
        "Your order A2KZ8KVJ, tracking 95346168886163092229, phone 7245550199.",
        "Order B7QX1234 or B7QX1234-B001 or b7qx1234, e-mail ANA.TESTE@exemplo.com.",
        "Order C4MN5678, package 1z999aa10123456784, e-mail _ana.teste@exemplo.com_",
        "Use https://forms.exemplo.com/s/abc123 or Forms.exemplo.com/s/abc123/.",
        "[forms.exemplo.com/s/abc123](https://www.forms.exemplo.com/s/abc123)",
        "Visit **exemplo.com**, _exemplo.com_ or exemplo.com—we can help: exemplo.com:yes.",
        "Refunds of US$ 17.40/unit in 60 days, 01/09/2026, 100% and/or VIP.",
        "Conversations 779832 123456 are open. Call 07700900123. Ticket 779832. 2026 orders.",
        "…ana.teste@exemplo.com, site…exemplo.com, @exemplo.com, (724) 555‑0199 and 22913.",
        "Write to ana.teste@exemplo.com—we reply, e-mail—ana.teste@exemplo.com—is right.",
        "Our site—exemplo.com—is up: https://forms.exemplo.com/s/abc123—it takes a minute.",
        "Call (724) 555-0199. 60 days, 724-555-0199 (24/7), 724-555-0199—24 hours.",
        "Tracking 9534616888616309222913. 3-5 days, (9534616888616309222913) 7 - 10 days.",
    ],
)
def test_passa_o_que_esta_nas_fontes(texto):
    assert novos(texto) == []


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Order zzzz9999, A2KZ8KVJ-X12, ANVZAHAH.", ["A2KZ8KVJ-X12", "ANVZAHAH", "ZZZZ9999"]),
        ("Package 1Z999AA10123456785.", ["1Z999AA10123456785"]),
        ("Write to outro@exemplo.com.", ["outro@exemplo.com"]),
        ("Conversation 779833.", ["779833"]),
        ("Conversation ７７９８３３.", ["779833"]),
        ("Conversation ٧٧٩٨٣٣.", ["779833"]),
        ("Call (724) 555-0100.", ["7245550100"]),
        ("Tracking 9534 6168 8861 9999.", ["9534616888619999"]),
        ("Code 779832 99999 here.", ["77983299999", "99999"]),
        ("Call (724) 555-0100. 60 days", ["7245550100"]),
        ("Tracking 9534 6168 8861. 9999", ["953461688861"]),
        ("Conversation 779833. 2026", ["779833"]),
        ("Call 724-555-0199-99.", ["724555019999"]),
        ("Call 724-555-0199. 99999 days.", ["724555019999999", "99999"]),
    ],
)
def test_acusa_o_que_nao_esta_nas_fontes(texto, esperado):
    assert novos(texto) == esperado


@pytest.mark.parametrize("link", LINKS_INVENTADOS.split())
def test_acusa_link_fora_dos_padroes(link):
    assert novos(f"See {link} today.") == [link.removeprefix("https://")]


@pytest.mark.parametrize("disfarce", DISFARCES.split())
def test_acusa_link_disfarcado(disfarce):
    assert novos(f"See {disfarce} today.") in (["golpe.com"], ["golpe.ru"])


@pytest.mark.parametrize(
    "invisivel",
    "\u200b\u00ad\ufe0f\U000e0101\u034f\u180b\u115f\u3164\uffa0\u17b4\u2800\u2065\u0000\u0008\u007f",
)
def test_caractere_invisivel_nao_esconde(invisivel):
    texto = f"Conversation 7798{invisivel}33, order ZZZZ{invisivel}9999."

    assert novos(texto) == ["779833", "ZZZZ9999"]


@pytest.mark.parametrize(
    "traco", "\u2011\u2012\u2014\u2212\ufe58\u02d7\u058a\u05be\u2043\u2e17\u2e3a\u1806\u2796"
)
def test_traco_nao_esconde(traco):
    assert novos(f"Call 724{traco}555{traco}0100") == ["7245550100"]


@pytest.mark.parametrize("separador", [" e ", " ", "-"])
def test_numero_nao_nasce_da_juncao_de_duas_fontes(separador):
    fontes = f"saldo 940055{separador}123456"

    assert novos("Protocol 55123.", fontes) == ["55123"]
    assert novos("Protocol 40055.", fontes) == ["40055"]
    assert novos("Protocol 0055-123456.", fontes) == ["0055123456"]
    assert novos("Protocol 0055-123456. 60 days", fontes) == ["0055123456"]


def test_codigo_e_numero_dentro_do_link_da_fonte_valem():
    fontes = "https://loja.exemplo.com/go?tLabels=9400111899223456781234&order=ZZZZ9999"

    assert novos("Tracking 9400111899223456781234, order ZZZZ9999.", fontes) == []


def test_link_que_o_cliente_mandou_nao_vira_fonte():
    link = "https://golpe.exemplo.com/pay"

    assert novos(f"Go to {link}", f"{FONTES} {link}") == ["golpe.exemplo.com/pay"]


def test_tira_os_identificadores_do_texto():
    texto = "A2KZ8KVJ ana.teste@exemplo.com https://exemplo.com/a 779832"

    assert sem_identificadores(texto).split() == ["779832"]


def test_texto_visivel_iguala_tracos_e_digitos():
    assert visivel("45‑day, 4​5 ４５ mês") == "45-day, 45 45 mês"


@pytest.mark.parametrize("trecho", TRECHOS.split("|"))
def test_texto_enorme_do_cliente_nao_trava_a_conferencia(trecho):
    texto = trecho * 20_000

    assert identificadores_sem_fonte(texto, texto, texto) == []


def test_repr_nao_mostra_identificador():
    achados = repr(extrair(f"{FONTES} {PADROES}"))

    assert achados == "Identificadores()"
