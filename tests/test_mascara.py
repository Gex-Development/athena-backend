import time
import unicodedata

import pytest

from athena.ferramentas.mascara import mascarar, sem_contato, sem_nome

VISA = "[cartão final 1111]"
VISA_EM_GRUPOS = "4111 1111 1111 1111"
NOTA_FISCAL = "3519 4111 1111 1111 1111 5500 1000 0012 3410 0012 3453"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("cartão 4111111111111111 ok", f"cartão {VISA} ok"),
        ("5555.5555.5555.4444", "[cartão final 4444]"),
        ("amex 3782 822463 10005", "amex [cartão final 0005]"),
        ("diners 3622 720627 1667", "diners [cartão final 1667]"),
        ("diners 30569309025904", "diners [cartão final 5904]"),
        ("diners 38520000023237", "diners [cartão final 3237]"),
        ("mastercard 2223003122003222", "mastercard [cartão final 3222]"),
        ("visa antigo 4222222222222", "visa antigo [cartão final 2222]"),
        ("4111111111111111123 456", f"{VISA} *** 456"),
        (f"{VISA_EM_GRUPOS} 110", f"{VISA} ***"),
        ("cartão 55555555555544441234 ok", "cartão [cartão final 4444] *** ok"),
        ("378282246310005 1234", "[cartão final 0005] ***"),
        ("378282246310005123", "[cartão final 0005] ***"),
        ("3782822463100051234", "[cartão final 0005] ***"),
        (f"{VISA_EM_GRUPOS}\n5555-5555-5555-4444\nfim", f"{VISA}\n[cartão final 4444]\nfim"),
        ("cartao_4111_1111_1111_1111.jpg", f"cartao_{VISA}.jpg"),
        ("41111111 11111111", VISA),
        ("3782+822463+10005", "[cartão final 0005]"),
        ("3622 720627+1667", "[cartão final 1667]"),
        ("pedido 1234+3782 822463 10005", "pedido 1234+[cartão final 0005]"),
        ("12/2026 4088 9957 9032 8924 987", "12/[cartão final 8924] ***"),
        ("20261128 4181 9989 3127 9549 987", "[cartão final 9549] ***"),
        ("cvv 2123", "cvv ***"),
        ("pedido 5432 4134 1176 3917 5697", "pedido [cartão] ***"),
        ("4088 3726 5346 4727 987 2029", "[cartão] ***"),
        ("20261128 4071 0643 3776 9592 1229 987", "[cartão] ***"),
        ("4088 5660 2066 7132 5127 8497 8481 6131", "[cartão final 7132] [cartão final 6131]"),
        (f"cartão: {VISA_EM_GRUPOS} cvv 123", f"cartão: {VISA} cvv ***"),
        (f"{VISA_EM_GRUPOS} 1234 5555 5555 5555 4444 567", f"{VISA} *** [cartão final 4444] ***"),
        (f"{VISA_EM_GRUPOS} {NOTA_FISCAL}", f"{VISA} {NOTA_FISCAL}"),
        ("４" + "１" * 15, VISA),
    ],
)
def test_cartao_vira_o_final(texto, esperado):
    assert mascarar(texto) == esperado


@pytest.mark.parametrize(
    "depois",
    ["123", "1234", "12/29 123", "4|29|123", "12/2029 - 123", "1229 123", "4/2029 123"],
)
def test_codigo_depois_do_cartao_some(depois):
    assert mascarar(f"{VISA_EM_GRUPOS} {depois} ok") == f"{VISA} *** ok"


@pytest.mark.parametrize("depois", ["12/29", "99 88 123", "12 29 12345", "13/29 123"])
def test_o_que_nao_e_codigo_fica(depois):
    assert mascarar(f"{VISA_EM_GRUPOS} / {depois}") == f"{VISA} / {depois}"


@pytest.mark.parametrize(
    "rotulo",
    ["cvv", "cvv: ", "CVV2 ", "CVC=", "cvn ", "CSC #", "cid ", "**CVV:** ", "cvv (", "cvv​:"]
    + ["cvv is ", "CVV code is: ", "my security code is ", "SECURITY CODE: ", "cvv number "]
    + ["código de segurança: ", "codigo de seguranca ", "cod seg ", "cód. seg. é ", "cvv eh "]
    + ["cvv-2 ", "CVV 2: ", "cvc-2: ", "cvv (2)", "C.V.V: ", "c.v.c. 2 ", "12/29cvv", "2029cvv "]
    + ["código de segurança do cartão: ", "código de segurança: ", "cvv﻿:﻿"]
    + ["código de seguridad es ", "CÓDIGO DE SEGURANÇA É "],
)
@pytest.mark.parametrize("codigo", ["123", "1234", "１２３"])
def test_codigo_com_rotulo_some(rotulo, codigo):
    saida = mascarar(f"{rotulo}{codigo} fim")
    assert saida.endswith("*** fim")
    assert codigo not in saida


@pytest.mark.parametrize("texto", ["cvv 12345", "cvv 12", "cod seguro 123", "xcvv 123", "cvv 2"])
def test_numero_que_nao_e_codigo_com_rotulo_fica(texto):
    assert mascarar(texto) == texto


@pytest.mark.parametrize(
    "separador",
    ["", " ", "     ", "-", " - ", "\xa0", " ", " ", "​", "‎", "﻿"]
    + ["–", "\n", "\r\n", "\t", "_", "/", "|", "\\", ".", ",", ";", ":", "*", "+"],
)
def test_qualquer_separador_entre_os_grupos(separador):
    assert mascarar(separador.join(VISA_EM_GRUPOS.split())) == VISA


@pytest.mark.parametrize(
    "texto",
    ["", "4111111111111112", "1234 5678", "0000 0000 0000 0000", "5511999999999"]
    + ["+5511999998888", "+4222222222222", "+55 11 99999-8888", "(11) 4002-8922"]
    + ["id 1711000000000008", "id 23456789012348", "id 612999988776657"]
    + ["4111 1111 1111 1234565", "4111 11111 1111 2343"]
    + ["pedido 123456", "pedidos 123456, 789012, 345678"]
    + ["A2KZ8KVI #301372", "R$ 1.234,56"]
    + ["CPF 123.456.789-09", "CNPJ 12.345.678/0001-95", "06/10/2026 15:30:00"]
    + ["linha 34191.79001 01043.510047 91020.150008 1 96610000002000"]
    + ["boleto 23793381286000000000300000000000000000000000", "instante 1732838400007"]
    + [f"nota 4002 {NOTA_FISCAL}", "rastreio 9400 4111 1111 1111 1111 15"]
    + ["rastreio 9101 3884 1621 8697 2830 96"],
)
def test_numeros_do_dia_a_dia_ficam(texto):
    assert mascarar(texto) == texto


def test_nota_fiscal_e_rastreio_com_digito_errado_nao_protegem_cartao():
    tres = f"{VISA_EM_GRUPOS} 5555 5555 5555 4444 4000 0566 5566 5556"
    assert mascarar(tres) == f"{VISA} [cartão final 4444] [cartão final 5556]"
    assert VISA in mascarar("3519 4111 1111 1111 1111 5700 1000 0012 3410 0012 3450")
    assert VISA in mascarar("9400 4111 1111 1111 1111 12")
    assert VISA in mascarar("1234 4111 1111 1111 1111 18")


@pytest.mark.parametrize("antes", ["+", "+55 11 ", "+1 (555) 123-4567 "])
def test_sinal_de_mais_nao_protege_cartao(antes):
    assert mascarar(f"{antes}{VISA_EM_GRUPOS}").endswith(VISA)


def test_mascarar_de_novo_nao_muda():
    uma_vez = mascarar(f"{VISA_EM_GRUPOS} 12/29 123, cvv: 456")
    assert mascarar(uma_vez) == uma_vez


@pytest.mark.parametrize("texto", ["1 " * 20_000, "cvv" + " " * 50_000, "cod" + "_" * 50_000])
def test_texto_enorme_volta_igual_e_rapido(texto):
    inicio = time.perf_counter()
    assert mascarar(texto) == texto
    assert time.perf_counter() - inicio < 5


def test_nome_do_cliente_sai_do_texto_e_palavra_parecida_fica():
    texto = "Hi, I'm ANA Inventada. Anastasia told me Ana's order will be late"
    esperado = "Hi, I'm [NAME]. Anastasia told me [NAME]'s order will be late"
    assert sem_nome(texto, "Ana Inventada") == esperado
    decomposto = unicodedata.normalize("NFD", "Mary-Jane José")
    mary = sem_nome("Dear mary-jane josé, Mary e José", decomposto)
    assert mary == "Dear [NAME], [NAME] e [NAME]"
    assert sem_nome(texto, None) == texto
    assert sem_nome("it will be late", "will") == "it [NAME] be late"
    assert sem_nome("ok com 559", "a@b.com") == sem_nome("ok com 559", "+1 559 363") == "ok com 559"


@pytest.mark.parametrize(
    ("texto", "nome", "esperado"),
    [
        ("meu nome é ana souza", "Ana Souza", "meu nome é [NAME]"),
        ("hi, ed here. ED LI", "Ed Li", "hi, [NAME] here. [NAME]"),
        ("thanks\nana", "Ana de Souza", "thanks\n[NAME]"),
        ("Ana de Souza ligou", "Ana de Souza", "[NAME] ligou"),
        ("I'm from Lima, sent to lima dias", "Lima Dias", "I'm from Lima, sent to [NAME]"),
        ("a fala de Ana", "Ana de Souza", "a fala de [NAME]"),
        ("Hello, Mr. Sample!", "Daniel Sample", "Hello, Mr. [NAME]!"),
        ("Hi maria, maria silva here", "maria Silva", "Hi [NAME], [NAME] here"),
        ("Cher cancelou; CHER, cher ami", "Cher", "[NAME] cancelou; [NAME], [NAME] ami"),
        ("Daniel, seu pedido; Souza pediu", "Daniel Souza", "[NAME], seu pedido; [NAME] pediu"),
        ("Lima, I moved from Lima", "Lima Dias", "[NAME], I moved from Lima"),
        ("o pedido da Maria", "Maria Silva", "o pedido da [NAME]"),
        ("oi, daniel aqui", "Daniel Souza", "oi, [NAME] aqui"),
        ("Mark, confirme; mark it", "Mark Brown", "[NAME], confirme; [NAME] it"),
        ("chega em 3 dias", "Ana Dias", "chega em 3 [NAME]"),
        ("send it to Daniel", "Daniel Souza", "send it to [NAME]"),
    ],
)
def test_nome_minusculo_ou_curto_sai_e_parte_sem_contexto_fica(texto, nome, esperado):
    assert sem_nome(texto, nome) == esperado


@pytest.mark.parametrize(
    ("texto", "nome", "esperado"),
    [
        ("my name is Ana Maria de Souza and I want", None, "my name is [NAME] and I want"),
        ("Meu nome é Ana Souza, quero cancelar", "Ana", "Meu nome é [NAME], quero cancelar"),
        ("Nome: maria Silva", None, "Nome: [NAME]"),
        ("the name of the product", None, "the name of the product"),
    ],
)
def test_nome_inteiro_depois_da_apresentacao_sai_mesmo_sem_contato(texto, nome, esperado):
    assert sem_contato(texto, nome) == esperado
