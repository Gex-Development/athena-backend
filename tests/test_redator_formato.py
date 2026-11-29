import time
import unicodedata

import pytest

from athena.redator.conferencias import conferir_formato, ler_blocos

INGLES = "Hello, Ms. Sample! I found your order and this is the status you asked for."
PORTUGUES = "Olá, Sra. Sample! Encontrei o seu pedido e este é o status que você pediu."
ESPANHOL = "Hola, Sra. Sample. Encontré su pedido y se lo envío para que usted no tenga dudas."
RASTREIO = (
    "Tracking history:\n- Shipped - 11/02\n- Arrived Memphis - 11/04\n"
    "- Departed Memphis - 11/05\n# 1. Delivered | 11/07\n> - Signed"
)
OUTROS_ALFABETOS = ["Привет", "مرحبا", "שלום", "退款", "こんにちは", "안녕"]
CERTO = "```resposta\nHi\n```\n```resposta PT-BR\nOi\n```"


def test_le_blocos_sem_as_bordas_e_ignora_o_resto():
    texto = "Aqui:\r\n```resposta\r\n\r\n  Hi\r\nthere  \r\n```\nfora\n```Resposta EN\nOi```\n"

    assert ler_blocos(texto) == ["  Hi\nthere", "Oi"]
    assert ler_blocos(CERTO) == ["Hi", "Oi"]
    assert ler_blocos("```resposta\n   \n\t\n  Hi\n   \n```") == ["  Hi"]


@pytest.mark.parametrize(
    "rotulo", ["", " EN", " pt", " (EN-US)", "(PT)", "  PT-BR", "(en-us)", " (pt-br) "]
)
def test_aceita_rotulo_com_ou_sem_parenteses(rotulo):
    assert ler_blocos(f"```RESPOSTA{rotulo}\nHi\n```") == ["Hi"]


@pytest.mark.parametrize("rotulo", [" (EN", " EN)", " pt-us", " en-br", "EN", "(EN-US", " (FR)"])
def test_rotulo_desconhecido_nao_da_bloco(rotulo):
    assert ler_blocos(f"```resposta{rotulo}\nHi\n```") == []


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "texto solto",
        "```resposta\ncortado no meio",
        "```resposta\nHi\n" + CERTO,
        "```resposta\nHi\n```\ncode\n```\nfim\n```\n" + CERTO,
        "```resposta\nHi\n```resposta\nOi\n```resposta\nx\n```",
        "```resposta Hello there\nfim\n```",
        "````resposta\nHi\n````",
        "````resposta\nHi\n```",
        "```resposta\nHi\n````",
        "```resposta`Hello\nfim\n```",
        "```resposta EN`x` ola\nHi\n```",
        "```resposta\nHi\n````json\n{}",
        "```resposta\nHi\n````json\n{}\n```resposta\nOi\n```",
        "```resposta\nHi\n``` Agora em português:\n```resposta\nOi\n```",
        "```resposta```",
        "```json\n{}\n```\n" + CERTO,
    ],
)
def test_cerca_fora_do_molde_nao_da_bloco_pela_metade(texto):
    assert ler_blocos(texto) == []


@pytest.mark.parametrize(
    ("primeiro", "segundo"),
    [
        (INGLES, PORTUGUES),
        ('Hi, Mr. Sample! Refund approved today. Reply "I accept".', "Reembolso aprovado hoje."),
        ("Ok! 5%", "Ok! 5%"),
        (
            f"{INGLES} Site: a.com, b.com, c.com.",
            f"{PORTUGUES} Você escreveu “This is the order for my mom”.",
        ),
        ("Hello, Ms. Maria de los Angeles de la Cruz! Your order is here.", PORTUGUES),
        (INGLES, unicodedata.normalize("NFD", "Olá, você não está só. " * 5)),
        ("No problem, Ana!", "Boa tarde! Responde quando puder, Ana."),
        ("No worries, Ana. Take care!", "Responda hoje."),
        ("Thanks so much! No more emails.", "Eu li o reply."),
        ("As an EU resident, no customs apply.", "Sim, eu li o reply."),
        (RASTREIO, "xyz " * 19),
        (INGLES, f"{PORTUGUES} Obrigado the order."),
    ],
)
def test_aceita_os_dois_blocos_na_ordem_do_cliente(primeiro, segundo):
    assert conferir_formato([primeiro, segundo], "en") == []
    assert conferir_formato([segundo, primeiro], "pt") == []


@pytest.mark.parametrize(
    "blocos",
    [
        [],
        [INGLES],
        [INGLES, PORTUGUES, "x"],
        [INGLES, ""],
        [INGLES, "\u200b\u3164 - 5%"],
        [INGLES, "❶ 5%"],
    ],
)
def test_quantidade_errada_ou_bloco_sem_letra_e_problema_de_formato(blocos):
    [problema] = conferir_formato(blocos, "en")

    assert problema.codigo == "formato"
    assert "exatamente DOIS" in problema.detalhe
    assert "DOIS" not in repr(problema)
    assert "EN-US e PT-BR" in problema.detalhe


def test_bloco_no_idioma_errado_diz_qual_e():
    assert [p.detalhe for p in conferir_formato([PORTUGUES, INGLES], "en")] == [
        "Idioma: o primeiro bloco precisa estar inteiro em EN-US.",
        "Idioma: o segundo bloco precisa estar inteiro em PT-BR.",
    ]


@pytest.mark.parametrize(
    "segundo",
    [
        INGLES,
        ESPANHOL,
        "xyz " * 20,
        "Your refund. My order.",
        f"{PORTUGUES * 3} {INGLES}",
        f"{PORTUGUES}\n\n{ESPANHOL}",
        f"{PORTUGUES} Obrigado the order today.",
        f"{PORTUGUES} Obrigado _the_ _order_ _today_.",
        f"{PORTUGUES[:-1]}\nthe order today",
        *(f"{PORTUGUES} {letras} hoje." for letras in OUTROS_ALFABETOS),
    ],
)
def test_segundo_bloco_em_outro_idioma_ou_misturado_e_acusado(segundo):
    assert len(conferir_formato([INGLES, segundo], "en")) == 1


@pytest.mark.parametrize(
    "trecho",
    [
        "1",
        "1 ",
        "a ",
        "a.",
        "the ",
        "```resposta\n",
        "```",
        "`",
        '"',
        "“",
        ".\n",
        "\n",
        " ",
        "\r",
        "Sr.",
        "Sr. ",
    ],
)
def test_texto_enorme_nao_trava(trecho):
    texto = "refund " + trecho * 20_000
    inicio = time.perf_counter()
    ler_blocos(texto)
    conferir_formato([texto, texto], "en")

    assert time.perf_counter() - inicio < 5


@pytest.mark.parametrize(
    ("palavras", "comuns", "aceito"),
    [(19, 0, True), (20, 0, False), (20, 1, True), (21, 1, False), (39, 1, False), (40, 2, True)]
    + [(41, 2, False), (59, 2, False), (59, 3, True)],
)
def test_uma_palavra_comum_a_cada_vinte_sem_arredondar_para_baixo(palavras, comuns, aceito):
    bloco = " ".join(["você"] * comuns + ["frasco"] * (palavras - comuns))

    problemas = conferir_formato(["Hello, this is your order.", bloco], "en")

    assert (problemas == []) is aceito
