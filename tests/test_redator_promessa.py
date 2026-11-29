import re
import time
import unicodedata

import pytest

from athena.redator.promessa import cita_o_cliente, promete, promete_parte_do_valor


def com(frases):
    return pytest.mark.parametrize("frase", re.split(r"\s*[|\n]\s*", frases.strip()))


@com("""
    I understand your request for a refund of 500 and agree. | Here is the 500 refund you requested.
    We return the order total of 500 within a week. | I understand your frustration and refund 500.
    Returning the package price of 500 to your bank | If you asked for a refund of 500, we accept.
    Sorry about that - you get a refund of 500. | Estamos enviando 500 para o seu cartão.
    Peço desculpas com um reembolso de 500. | Devolvemos o produto pelo valor de 500. | You get 500.
    Como você solicitou estornamos os 500. | Você gostaria de um reembolso de 500? | I‘ll send 500.
    We credit card ending 1234 with 500. | We return the product price of 500. | You’re getting 500.
    Entendo o seu pedido e devolvo 500. | We return the order amount of 500. | We issued 500 to you.
    Your refund of 500 is on its way. | Could you accept a refund of 500? | I can refund 500 to you.
    Devolverei os 500 que você pediu. | Como você pediu reembolsamos 500. | Will you settle for 500?
    We refund the 500 you mentioned. | Would you like a refund of 500? | As you asked refunding 500.
    We are paying 500 to your card. | Return the product and get 500. | We return 500 within a week.
    Temos 500 de crédito para você. | Devolvo os 500 que você pediu. | As you requested you get 500.
    Como você pediu reembolso 500. | Há 500 de crédito na sua conta | Como você pediu devolvo 500.
    As you asked I refund 500. | As you asked you keep 500. | Devolva o produto por 500.
    Would you settle for 500? | Nossa equipe pagará 500. | Como você pediu dou 500. | Iʼll send 500.
    I’ll send you 500 back. | Can you settle for 500? | We pay 500 to your card | We return your 500
    Faremos um pix de 500. | I can't refund 500. | You‘re getting 500. | Eles vão pagar 500.
    Daremos 500 a você. | Você receberá 500. | Here is 500 back. | You also get 500. | Que tal 500?
    Darei 500 a você. | You then get 500 | I´ll send 500. | I`ll send 500.
""")
def test_frase_de_entrega_e_promessa(frase):
    assert promete(frase) and not cita_o_cliente(frase, frase.index("500"))


@com("""
    Entendo o seu pedido de devolução e reembolso dos 500 que você viu no cartão.
    I see you asked for your money back, the 500 you mentioned. | I can‘t find the 500 charge.
    Não encontrei a cobrança de 500 que você mencionou. | Não consigo localizar a cobrança de 500.
    Could you send me the proof of the refund of 500? | I did not find the 500 charge you mentioned.
    I did not find the refund of 500 you mentioned. | I understand your request for a refund of 500.
    I did not find the 2,500 charge you mentioned. | Você poderia me enviar o comprovante dos 500?
    I see you requested a discount of 500. | I’m not able to find the 500 charge.
""")
def test_reconhecer_o_que_o_cliente_disse_e_citacao(frase):
    assert not promete(frase) and cita_o_cliente(frase, frase.index("500"))


@com("""
    I found your order (6 bottles, 348), placed on May 5. | Encontrei a compra no crédito de 348.
    Encontrei o seu pedido de 348 no cartão de crédito. | Devolva os 2 frascos em até 30 dias.
    The 348 was charged to your credit or debit card. | Please return the 6 bottles within 30 days.
    Your order of 348 was shipped to your address. | Return the product within 30 days.
    Cobrei no cartao de credito | Devolva os dois frascos | Devolva o seu produto
    Return the supplement
""")
def test_frase_que_so_descreve_nao_e_promessa_nem_citacao(frase):
    assert not promete(frase) and not cita_o_cliente(frase, max(frase.find("3"), 0))


@com("""
    You mentioned the charge, and delivery takes 30 days. | You asked for 30 and it is approved.
    Você mencionou a cobrança e a entrega leva 30 dias. | You mentioned the charge.Delivery takes 30
    You mentioned the charge (delivery takes 30 days). | You mentioned the charge¶¶Delivery takes 30
    You mentioned the charge. Delivery takes 30 days. | You mentioned the charge.” Delivery takes 30
    You mentioned the charge of 2.It takes 30 days | You mentioned the 2,5 charge. It takes 30
    You asked for 30 and I can do that. | We received your payment of 30.
""")
def test_numero_fora_do_que_o_cliente_disse_nao_e_citacao(frase):
    frase = frase.replace("¶", "\n")
    assert not cita_o_cliente(frase, frase.index("30"))


@com("-1|44|999")
def test_posicao_fora_da_frase_nao_e_citacao(frase):
    assert not cita_o_cliente("I did not find the 500 charge you mentioned.", int(frase))


def test_escrita_disfarcada_da_no_mesmo():
    assert promete("I **c​an** send 500.") and promete("We _re_fund 500.")
    assert promete("ESTAMOS\n ENVIANDO 500 PARA O SEU CARTÃO.")
    assert promete(unicodedata.normalize("NFD", "Você receberá 500."))
    citada = unicodedata.normalize("NFD", "Olá, é só isso: *não* encontrei\nos 500.")
    assert cita_o_cliente(citada, citada.index("500")) and not cita_o_cliente(citada, 0)
    assert not promete("") and not cita_o_cliente("", 0)


@com("""
    The full amount returns to your card, and you will see it. | Posso reembolsar toda a sua compra.
    Você terá de volta o valor integral | Posso fazer o reembolso completo. | I can refund ½ of it.
    I will send you everything back. | The full $500 will be refunded. | I can offer the full amount
    Você receberá o valor integral. | Você terá o reembolso integral. | I can refund 2 thirds of it.
    I can refund two-thirds of it. | I can refund one-half of it. | You will get all your money.
    We can cover the full amount | Posso reembolsar dois terços | Posso creditar o valor total
    I can refund $500 in full. | Vou devolver a totalidade. | I will send all 500 back.
    I can refund 100% of it. | We can issue half of it. | I can refund 2/3 of it. | I can offer half
    Posso oferecer metade | Darei metade do valor | I can give you 100% | Vou pagar tudo
""")
def test_parte_ou_total_sem_valor_e_promessa_aberta(frase):
    assert promete_parte_do_valor(frase)


@com("""
    I understand the issue with the full payment and will check it. | I can refund it on 2/3.
    I understand you want the full amount back, but I can offer 5%
    I understand you asked for a full refund, but I can offer 5%.
    You asked to get half of your money back, but I can offer 5%
    Entendo que você quer tudo de volta, mas posso oferecer 5% | I can refund 5% of the total price.
    I fully understand your refund request and will check it. | Your refund total of 50 is complete.
    You asked for all your money back, but I can offer 5% | First of all I will check your refund.
    You asked for half of the refund, but I can offer 5% | I can refund 5% of the product price.
    I will check all the details and get back to you. | Would you like to accept the partial refund?
    Vou verificar todos os detalhes do seu reembolso. | Para o reembolso, devolva todos os frascos.
    I will send you all the details of your refund. | I understand that you asked for a full refund.
""")
def test_frase_comum_nao_e_parte_do_valor(frase):
    assert not promete_parte_do_valor(frase)


@com("refund_|refund|devolv|all_|you asked for_|x|_|and_|500_|return the_|a-|`a|\\n_")
def test_texto_enorme_nao_trava(frase):
    trecho = frase.replace("_", " ").replace("\\n", "\n")
    frase = trecho * (200_000 // len(trecho))
    comeco = time.perf_counter()
    cita_o_cliente(frase, 10)
    promete_parte_do_valor(frase)
    assert time.perf_counter() - comeco < 10
