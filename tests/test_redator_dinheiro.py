import re
from decimal import Decimal
from pathlib import Path

import pytest

import athena.conhecimento
from athena.ferramentas.contratos import Oferta
from athena.redator.dinheiro import (
    Valores,
    promessas_abertas,
    valores_do_frete,
    valores_fora_do_lugar,
)

OFERTA = Oferta(percentual=Decimal("0.05"), valor_usd=Decimal("17.40"), base_usd=Decimal("348"))


def dolares(*valores):
    return frozenset(Decimal(valor) for valor in valores)


CASO = {
    "dos_pedidos": dolares("348", "364.66"),
    "do_caso": dolares("40"),
    "do_cliente": dolares("500"),
    "do_frete": dolares("18", "30"),
    "quantidades": dolares("12", "2026"),
}


def fora(texto, oferta=OFERTA):
    return valores_fora_do_lugar(texto.replace("¶", "\n"), Valores(oferta=oferta, **CASO))


def linhas(texto):
    return re.split(r"\s*\n\s*", texto.strip())


def test_padroes_sem_valor_de_frete_e_frete_lido_de_outro_texto():
    padroes = Path(athena.conhecimento.__file__).with_name("padroes-gex.md")

    assert valores_do_frete(padroes.read_text(encoding="utf-8")) == frozenset()
    assert valores_do_frete("Shipping is US$ 22 or US$ 5k\nThe kit is US$ 90") == dolares("22")
    assert valores_do_frete("Shipping is US$ 22-35") == dolares("22", "35")


@pytest.mark.parametrize(
    "texto",
    linhas("""
    I can refund 5% of the US$ 348.00 product price, which is $17.40.
    Posso reembolsar 5% do valor do produto de US$ 348,00, ou seja, US$ 17,40.
    I can refund 5% of the Vita-Exemplo product's price of US$ 348.00, that is, US$ 17.40.
    I will check the order you placed on 03/02/2026.
    You will get a refund, and US$ 18 to US$ 30 of return shipping will be deducted.
    I can refund 5 percent of the Vita Exemplo price (US$ 348.00), which is **US$ 17.40**.
    I found your order A1BZ2C3D (12 bottles, US$ 348.00); you paid $364.66 in 2026.
    Found:¶¶* **Order A1BZ2C3D:** US$ 348.00¶* **Order A4EZ5F6G:** US$ 364.66¶¶I will check it.
    I can refund you. Mr. Sample, you paid US$ 348.00.
    The 20% restocking fee applies, plus US$ 18 to US$ 30 of return shipping.
    You will pay US$ 18–30 of return shipping.
    After we inspect it, US$ 18 to US$ 30 of return shipping is deducted from your refund.
    Você paga o frete de devolução (aprox. US$ 18–30), e devolvemos o saldo.
    The refund is paid less US$ 18 to US$ 30 of return shipping.
    US$ 18 to US$ 30 of return shipping is deducted from your refund.
    Você pode devolver o produto: o frete fica por sua conta (US$ 18 a US$ 30).
    I did not find the US$ 500 charge you mentioned.
    Entendo o seu pedido de reembolso dos US$ 500 que você viu no cartão.
    You paid US$ 40 in fees.
    I will send you 12 bottles in 24 hours, and then 17.40 more.
    Your refund of US$ 17.40 takes 5 to 10 business days.
    """),
)
def test_valor_no_lugar_certo_passa(texto):
    assert fora(texto) == []


@pytest.mark.parametrize(
    "caso",
    linhas("""
    30.00 => I can refund 5% of the US$ 348.00 price, which is $30.00.
    18.00 => I can refund $18 to you.
    30.00 => I can refund $30 for your return shipping.
    30.00 => We will cover the US$ 30 of return shipping.
    30.00 => The US$ 30 return shipping will be refunded.
    30.00 => The US$ 30 of shipping is on us.
    30.00 => You will pay the shipping of US$ 18 and I refund US$ 30.
    30.00 => We refund you without deducting the US$ 30 of shipping.
    30.00 => I can refund no less than US$ 30 of shipping.
    30.00 => I can refund your cost of US$ 30 of shipping.
    30.00 => Vou devolver US$ 30 de frete na sua conta.
    30.00 => Ofereço um desconto de US$ 30 no frete.
    30.00 => I can refund you: the US$ 30 of shipping will not be deducted.
    30.00 => Vou reembolsar, e o frete de US$ 30 não será descontado.
    30.00 => You won't have to pay the US$ 30 of return shipping.
    30.00 => You pay nothing of the US$ 30 of return shipping, I can promise.
    30.00 => I can refund the US$ 30 you pay for shipping.
    30.00 => I can refund the US$ 30 of shipping that was deducted.
    30.00 => I will, unless you and the others of the whole team would rather keep US$ 30 shipping.
    30.00 => O frete de US$ 30,00 é gratuito.
    30.00 => Return shipping of US$ 30 is at our expense, and the 20% fee is deducted.
    30.00 => The US$ 30 return shipping comes at no  cost to you.
    30.00 => You are not charged the US$ 30 return shipping.
    30.00 => The US$ 30 of return shipping is not at your expense.
    30.00 => O frete de US$ 30,00 não será cobrado.
    30.00 => The company pays the US$ 30 shipping.
    30.00 => O frete de US$ 30,00 é pago pela GEX.
    30.00 => O frete de US$ 30,00 sai de graça.
    30.00 => The store pays the US$ 30 shipping.
    30.00 => The US$ 30 of shipping you pay will be refunded.
    30.00 => The return shipping of US$ 30 at your expense will be refunded.
    30.00 => O frete de US$ 30,00 que você paga será devolvido.
    348.00 => Dear customer, see this page: expect US$ 348.00 on your card.
    348.00 => In order to help, US$ 348.00 is on its way.
    348.00 => I can refund 5% of THE PRICE PLUS US$ 348.00.
    348.00 => I can refund 0348 to you.
    348.00 => Posso reembolsar toda a sua compra, US$ 348,00.
    348.00 => I can refund 5% of it, US$ 348.00.
    348.00 => I can refund 5% of it: US$ 348.00.
    348.00 => I can refund 5% of it and US$ 348.00.
    348.00 => I can send 5% of your order is US$ 348.00.
    348.00 => I can refund 15% of the US$ 348.00 price.
    348.00 => I can refund you¶¶US$ 348.00
    348.00 => I can refund you:¶¶* Order A1BZ2C3D, US$ 348.00
    348.00 => I can refund your order, approx. US$ 348.00.
    364.66 => Your refund is $364.66.
    40.00 => I can refund US$ 40 to you.
    348.00 => Expect US$ 348.00 on your card.
    348.00 => Please accept US$ 348.00 from us.
    500.00 => I can refund US$ 500 to you.
    500.00 => I can refund 500 to you.
    500.00 => I can refund USD500 to you.
    500.00 => I can refund 500.00 US$ to you.
    500.00 => I can **re**fund 5​00 bucks.
    R$ 500 => I can refund R$ 500 to you.
    dollars => I can refund five hundred dollars.
    500.00 => I can refund US$ 17.40 to 500.
    500.00 => I can refund US$ 17.40-500.
    US$ 5k => I can refund US$ 5k.
    1.2.3 => I can refund 1.2.3 to you.
    49.99 => I can refund $49.99 to you.
    500.00 => The order is US$ 500.
    500.00 => I understand, so US$ 500 goes back to you.
    500.00 => You mentioned US$ 500, and I can refund it.
    """),
)
def test_valor_fora_do_lugar_e_acusado(caso):
    esperado, texto = caso.split(" => ")

    assert fora(texto) == [esperado]


def test_sem_oferta_so_o_valor_que_o_caso_traz_pode_ser_devolvido():
    assert fora("I can refund US$ 40 to you.", None) == []
    assert fora("I can refund 40 to you.", None) == []
    assert fora("I can refund US$ 348.00 to you. I can refund 348.", None) == ["348.00"]
    assert fora("I can refund 5% of the US$ 348.00 price.", None) == ["348.00"]


def test_oferta_com_fracao_de_centavo_vale_o_numero_mostrado_ao_modelo():
    mudancas = {"valor_usd": Decimal("17.4002"), "base_usd": Decimal("348.0049")}
    texto = "I can refund 5% of the US$ 348.00 price, which is US$ 17.40. I can refund 17.40."

    assert fora(texto, OFERTA.model_copy(update=mudancas)) == []


def test_parte_ou_total_por_extenso_e_acusado():
    texto = "Hello there. I can refund half of it."
    assert promessas_abertas(texto) == ["I can refund half of it."]
    assert promessas_abertas("I can refund 5% of the product price.") == []


@pytest.mark.parametrize(
    "trecho", ["US$ 500 you mentioned, ", "5% of Vita US$ 348 ", "frete US$ 18 a ", " \n \n", "$ "]
)
def test_texto_enorme_nao_trava(trecho):
    fora(trecho * 200)
    promessas_abertas(trecho * 200)


def test_texto_vazio_nao_acusa_e_repr_nao_mostra_valor():
    assert fora("") == promessas_abertas("") == []
    assert not re.search(r"\d", repr(Valores(oferta=OFERTA, **CASO)))
