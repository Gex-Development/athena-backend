import re
from pathlib import Path

import briefing_falso
import pytest

import athena.conhecimento
from athena.ferramentas.contratos import Oferta
from athena.redator.briefing import PedidoDoBriefing
from athena.redator.rascunho import conferir_rascunho

PADROES = Path(athena.conhecimento.__file__).with_name("padroes-gex.md").read_text("utf-8")
INGLES = """Hello, Mr. Daniel Sample! My name is Helena, and I will take care of your case.
I found your order **A1BZ2C3D** (6 bottles, **US$ 348.00**), placed on 09/01/2026. To help you, I \
can refund 5% of the US$ 348.00 product price, which is **$17.40**.
Please reply "I accept" to this message.
Helena Prado | Vita Exemplo Product Specialist"""
PORTUGUES = """Olá, Sr. Daniel Sample! Me chamo Helena, e vou cuidar do seu caso.
Encontrei o seu pedido **A1BZ2C3D** (6 frascos, **US$ 348,00**), feito em 01/09/2026. Para ajudar \
você, posso reembolsar 5% do valor do produto de US$ 348,00, ou seja, **US$ 17,40**.
Por favor, responda "Eu aceito" a esta mensagem.
Helena Prado | Especialista do Produto Vita Exemplo"""
ESPANHOL = """Hola, Sr. Daniel Sample! Me llamo Helena, y voy a cuidar de su caso.
Encontré su pedido **A1BZ2C3D** (6 frascos, **US$ 348.00**), realizado el 01/09/2026. Para \
ayudarle, puedo reembolsar el 5% del valor del producto de US$ 348.00, es decir, **US$ 17.40**.
Por favor, responda "Acepto" a este mensaje.
Helena Prado | Especialista del Producto Vita Exemplo"""
CASO = {
    "mensagens_do_cliente": "You promised a 45-day guarantee. Refund me 50%, US$ 500, now!",
    "produto": "Vita Exemplo",
    "oferta": Oferta(percentual="0.05", valor_usd="17.40", base_usd=348),
    "nao_dizer": "não citar 99 frascos",
    "pedidos": [
        PedidoDoBriefing(
            codigo="A1BZ2C3D", quantidade=6, valor_sem_taxas_usd=348, comprado_em="2026-09-01"
        )
    ],
}


def problemas(ingles=INGLES, portugues=PORTUGUES, **mudancas):
    caso = briefing_falso.briefing(**CASO | mudancas)
    blocos = {"pt": [portugues, ingles], "es": [ESPANHOL, portugues]}.get(
        caso.idioma, [ingles, portugues]
    )
    return conferir_rascunho(blocos, caso, PADROES)


def com_frase(frase, **mudancas):
    achados = problemas(INGLES.replace("Please reply", f"{frase} Please reply"), **mudancas)
    return {p.codigo for p in achados}


def test_rascunho_certo_passa_nos_tres_idiomas_do_cliente():
    assert problemas() == problemas(idioma="pt") == problemas(idioma="es") == []
    ingles_no_lugar = conferir_rascunho(
        [INGLES, PORTUGUES], briefing_falso.briefing(idioma="es"), ""
    )
    assert "inteiro em espanhol" in ingles_no_lugar[0].detalhe


@pytest.mark.parametrize(
    ("frase", "codigos"),
    [
        ("You have the 45-day guarantee.", {"prazo"}),
        ("The guarantee is 60 months.", {"prazo"}),
        ("The restocking fee is 15%.", {"oferta"}),
        ("I can refund 50% to you.", {"oferta"}),
        ("I can refund half of it.", {"oferta"}),
        ("I can refund US$ 500 to you.", {"checagem"}),
        ("I can refund $18 to you.", {"checagem"}),
        ("I can refund 500 bucks.", {"checagem"}),
        ("You get US$ 30.00 for each one.", {"checagem"}),
        ("The upsell is yours.", {"checagem"}),
        ("I can refund your whole purchase, US$ 348.00.", {"checagem", "oferta"}),
        ("We have 99 bottles for you.", {"numero"}),
        ("Your other order is A9ZZ9999.", {"identificador"}),
        ("Your other order is AIJZDUEV.", {"identificador"}),
        ("Pay at www.golpe.exemplo.com for it.", {"identificador"}),
        ("You paid US$ 348,00.", {"formato"}),
        ("Our guarantee covers 60 days from the purchase.", set()),
        ("The 20% restocking fee applies, and you pay the return shipping.", set()),
        ("Your bank may take 5 to 10 business days to show it.", set()),
        ("Your refund has the 20% administrative fee deducted.", set()),
        ("I did not find the US$ 500 charge you mentioned.", set()),
        ("I understand that you mentioned 45 days.", set()),
    ],
)
def test_cada_furo_tem_o_seu_codigo_e_regra_dos_padroes_passa(frase, codigos):
    assert com_frase(frase) == codigos


def test_o_que_quem_assina_informou_vale_como_fonte():
    frase = "I can refund 15%, US$ 52.20, to you."
    macro = "Ofereça 15%, US$ 52.20. Crédito anterior: US$ 17.40"

    assert com_frase(frase) == {"numero", "oferta", "checagem"}
    assert com_frase(frase, oferta=None, macro_do_analista=macro) == {"oferta", "checagem"}
    textos = (
        "Hello, this is the offer for you: a refund of 15%, US$ 52.20.",
        "Olá, esta é a oferta para você: um reembolso de 15%, US$ 52,20.",
    )
    assert problemas(*textos, oferta=None, macro_do_analista=macro) == []


def test_campo_do_cliente_nao_autoriza_prazo_nem_valor():
    prazo = com_frase("You have 90 days guarantee.", cliente="Daniel Sample guarantee 90 days")
    assert prazo == {"prazo", "numero"}
    for campo in ("cliente", "pedido_a_cancelar"):
        achados = com_frase("I can refund US$ 501 to you.", **{campo: "Daniel Sample US$ 501"})
        assert "checagem" in achados


def test_o_que_quem_assina_manda_incluir_vale_como_identificador():
    contato = {"personalizacao": "Meu e-mail é ajuda@exemplo.com, telefone 724 555 0199"}

    assert com_frase("Write to ajuda@exemplo.com.", **contato) == set()
    assert com_frase("Call me at 724 555 0199.", **contato) == set()
    assert com_frase("Write to ajuda@exemplo.com.") == {"identificador"}


def test_ficha_descreve_o_produto_e_nao_vira_oferta():
    ficha = {"ficha_do_produto": "Contém 95% de curcumina. Kit de 6 frascos por US$ 294.00"}

    assert com_frase("It contains 95% curcumin.", **ficha) == set()
    assert com_frase("I can refund 95%.", **ficha) == {"oferta"}
    assert com_frase("It costs US$ 294.00 today.", **ficha) == {"checagem"}


def test_limite_de_sms_vale_so_para_o_texto_do_cliente():
    longo = " Thank you for your patience with us." * 50
    muito = " Obrigada pela sua paciência com a gente." * 50

    assert [p.codigo for p in problemas(INGLES + longo, canal="sms")] == ["checagem"]
    assert problemas(INGLES, PORTUGUES + muito, canal="sms") == []


def test_cada_bloco_e_conferido_no_seu_formato_e_sem_os_dois_nada_mais_e_conferido():
    tortos = problemas(INGLES, PORTUGUES.replace("US$ 17,40", "US$ 17.40"))
    caso = briefing_falso.briefing(**CASO)

    assert [p.codigo for p in tortos] == ["formato"]
    assert [p.codigo for p in conferir_rascunho(["Só 47 blocos"], caso, "")] == ["formato"]


def test_sem_produto_a_assinatura_e_so_o_nome_de_quem_assina():
    sem = {"produto": None, "ficha_do_produto": None}
    so_nome = (
        INGLES.replace(" | Vita Exemplo Product Specialist", ""),
        PORTUGUES.replace(" | Especialista do Produto Vita Exemplo", " | BackOffice Team"),
    )

    assert [p.codigo for p in problemas(**sem)] == ["formato"]
    assert [p.codigo for p in problemas(so_nome[0], PORTUGUES, **sem)] == ["formato"]
    assert problemas(*so_nome, **sem) == []


def test_problema_repetido_aparece_uma_vez_e_o_repr_nao_mostra_o_caso():
    achados = problemas(INGLES + "\nThe upsell", PORTUGUES + "\nO upsell")
    assert [p.codigo for p in achados] == ["checagem"]

    achados = problemas(INGLES + "\nI can refund US$ 500, 50%, A9ZZ9999, 99 in 45 days.")
    assert {p.codigo for p in achados} == {"prazo", "numero", "identificador", "oferta", "checagem"}
    assert not re.search(r"\d", repr(achados))
