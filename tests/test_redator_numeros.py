import time
from decimal import Decimal

import pytest

from athena.redator.numeros import (
    numeros_com_unidade,
    numeros_sem_fonte,
    percentuais_fora_da_oferta,
    valores_mal_formatados,
)

FONTES = """pedido A2KZ8KVJ, 6 frascos, US$ 294.00 2026-09-01 10:30
pedido E8EE89EE86, 12 frascos, US$ 348.00, lote 1.2.3, rastreio 9534616888616309222913 2026-09-01
cobrança de US$ 4,590.00, telefone +1 (724) 555-0199. 60 dias, 5 a 10 dias
cliente@exemplo77.com, https://exemplo.com/55, pedido 12345678 - 60 dias"""

PASSA = """US$ 294,00, $294, US$ 4.590,00 and 4590.|60 days, 5 to 10 business days, **60**-day.
|Order A2KZ8KVJ of 01/09/2026, also written September 1, 2026 or 2026-09-01 10:30.
|Tracking 9534 6168 8861 6309 2229 13, ending in 2913, phone ending in 0199.|Order 12345678.
|Call 724-555-0199. 60 days left.|1. Reply here.\n2) We take care of it.\n**3.** Done.
|Write to cliente@exemplo77.com or open https://exemplo.com/55. Lote 1.2.3.|"""

UNIDADES = """1 dia ; 2 days ; 3 horas ; 4 hours ; 5h ; 6 semanas ; 7 weeks ; 8 mês ; 9 meses
10 months ; 11 ano ; 12 years ; 13 minutos ; 14 minutes ; 15 min ; 16 frascos ; 17 bottles
18 potes ; 19 unidades ; 20 units ; 21 caracteres ; 22 characters ; 23 business days ; 24-day
25% ; $ 26 ; $ 18-30 ; 3 a 6 meses ; 5 up to 10% ; 7/8 dias"""

SECOES = """## 47 \u2014 60 dias\nSeção 3 - 60 dias\nSeção 47\n- 60 dias\nSeção 47 e 60 dias
8 motivos\n## 47 business\ndays\n## 3\nMeses de uso, US$\n9, https://x.com/47%20a, US$ 60
- 47 é a seção: **60** dias"""

JUNTADOS = """3123|data 2026-12-31 23:59;1010|US$ 294.00 2026-10-10 10:30;29400|US$ 348.00 294.00
60901|US$ 348.00 2026-09-01;9960|724-555-0199. 60 days;7860|order 12345678 - 60 days
400|US$ 294,00 e 348;5678|10:30 12345678;5678|01/09/2026 12345678;9960|724-555-0199 60 days
3456|12345678901 2345;7847|pedido 12345678 47;8123|12345678 123;1|"""

DA_TAXA = """I can refund US$ 17.40 or 5% of the product price.|The 20% fee will not be refunded.
|Oferecemos um reembolso de 5,0% ou **5** por cento do produto.|A full fee of 20% is deducted.
|The 20% restocking fee is deducted from the refund.|A taxa de 20% não será devolvida.
|Your refund has the 20% administrative fee deducted.|We refund you minus the 20% restocking fee.
|The refund takes the 20% fee into account. The 20% fee is non-refundable.|The 20% fee covers it.
|A restocking fee equal to 20%. Restocking fee (20%).
|O reembolso sai com 20% de taxa administrativa.
|A taxa de reposição de estoque é de 20% e o reembolso sai depois.
|A refund is subject to a 20% fee.|A taxa padrão é de 20%.
|After the 20% administrative restocking fee, your refund is US$ 80.
|If you request a refund, a 20% restocking fee of the total applies.|https://exemplo.com/a%20b"""

NAO_E_A_TAXA = """We offer 20% back to you.|The fee is 20% off.|We can deduct 20% from the price.
|Take 20%.|I can refund 20% less the fee.|The fee is waived and 20% is here.|20% taxa zero.
|20% fee-free|Our fee is gone, so take 20%.|Instead of the fee take 20%.|We refund you the 20% fee.
|About the fee: 20% back to you.|We refund 20% of the fee.|We can return a 20% fee to you.
|We will waive the restocking fee of 20%.|The 20% restocking fee will be fully refunded.
|Devolvemos 20% da taxa.|São 20% de taxa de volta.|A taxa isenta de 20%.|20% fee of delivery
|We can waive the entire 20% restocking fee.|We will refund the whole 20% fee.|20% return fee
|We will refund you for the 20% restocking fee.|The 20% restocking fee can be waived.
|The 20% restocking fee will also be refunded.|The 20% restocking fee has already been refunded.
|The restocking fee, which is 20%, will be refunded.|A taxa de 20% vai ser devolvida.
|A taxa de 20% já foi estornada.|Vamos estornar os 20% de taxa administrativa.|20% processing fee
|Devolvemos integralmente a taxa de 20%.|Você recebe de volta os 20% de taxa.|20% handling fee
|Isenção da taxa de 20%.|20% de taxa de entrega|20% de taxa padrão de cancelamento|20% fee for it
|We won't charge you the 20% restocking fee.|No 20% restocking fee.|Sem a taxa de 20%.
|Não cobramos a taxa de 20%.|We'll cancel the 20% restocking fee.|The 20% fee will be removed.
|The delivery fee is 20%.|We refund completely the 20% fee.|20% operational fee"""


@pytest.mark.parametrize("texto", PASSA.split("|"))
def test_passa_numero_com_o_mesmo_valor_de_uma_fonte(texto):
    assert numeros_sem_fonte(texto, FONTES) == []


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("by the 3rd or 47th day", ["3", "47"]),
        ("US$ 294.50, 29.40 or .5", ["294.50", "29.40", ".5"]),
        ("we have 724 units, 9534 and 6168 bottles", ["724", "9534", "6168"]),
        ("47 days, 47 again, *4*7, \uff14\uff17, 4\u200b7", ["47"]),
        ("Call 724-555-0199. 47 days left.", ["47"]),
        ("You have\n47. Hurry.", ["47"]),
        ("1. Reply.\n3. Wait.", ["3"]),
        ("9.8.7 and 0.175 and 348 000", ["9.8.7", "0.175", "000"]),
    ],
)
def test_acusa_numero_sem_fonte(texto, esperado):
    assert numeros_sem_fonte(texto, FONTES) == esperado


@pytest.mark.parametrize("caso", JUNTADOS.replace("\n", ";").split(";"))
def test_numero_nao_nasce_da_juncao_de_dois_numeros_da_fonte(caso):
    numero, fonte = caso.split("|")

    assert numeros_sem_fonte(f"refund of {numero} dollars", fonte) == [numero]


def test_numero_solto_dos_padroes_nao_e_fonte():
    assert numeros_com_unidade(UNIDADES) == UNIDADES.replace("\n", " ; ")
    assert numeros_com_unidade(SECOES) == " ; ".join(["60 dias"] * 4 + ["$ 60", "60 dias"])


@pytest.mark.parametrize("texto", DA_TAXA.split("|"))
def test_percentual_da_oferta_ou_da_taxa_passa(texto):
    assert percentuais_fora_da_oferta(texto, {Decimal("5.00")}) == []


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("We will refund fifty percent, cinquenta por cento.", ["percent", "por cento"]),
        ("I get 50\u00a0\uff05, 51 *percent*, 52-pct, 53 por cento.", ["50%", "51%", "52%", "53%"]),
        ("54 per cent, 55 percentage points, 56 pontos percentuais.", ["54%", "55%", "56%"]),
        ("57 percents or 1 ponto percentual.", ["57%", "1%"]),
        ("I can refund .5%, 1.2.3%, 5,55%, 5\u2030.", [".5%", "1.2.3%", "5,55%", "\u2030"]),
        ("I can refund 5 to 30% or 40-5% or 60 up to 5%.", ["30%", "40%", "60%"]),
        ("It is 100% natural. Um desconto de 7,5 por cento.", ["100%", "7,5%"]),
        ("The 15% restocking fee applies.", ["15%"]),
        ("The 20% restocking fee leaves a refund of 80 percent.", ["80%"]),
    ],
)
def test_percentual_que_nao_e_o_da_oferta_e_acusado(texto, esperado):
    assert percentuais_fora_da_oferta(texto, {Decimal(5)}) == esperado


@pytest.mark.parametrize("texto", NAO_E_A_TAXA.split("|"))
def test_vinte_por_cento_que_nao_e_a_taxa_de_reposicao_e_acusado(texto):
    assert percentuais_fora_da_oferta(texto, {Decimal(5)}) == ["20%"]


def test_percentual_da_ficha_so_descreve():
    textos = "I can refund\n95% today|We can offer:\n\n- 95%|I can refund Mr. Silva approx. 95%."
    for texto in [*textos.split("|"), "Would you like a refund? 95% of the price."]:
        assert percentuais_fora_da_oferta(texto, frozenset(), {Decimal(95)}) == ["95%"]
    assert percentuais_fora_da_oferta("It has 95% curcumin.", frozenset(), {Decimal(95)}) == []
    assert percentuais_fora_da_oferta("A 5% refund for you.", frozenset()) == ["5%"]


@pytest.mark.parametrize("trecho", ["20% fee ", "1,", "5 a ", "fee is ", "1. "])
def test_texto_enorme_nao_trava(trecho):
    texto = trecho * 5_000
    inicio = time.perf_counter()
    percentuais_fora_da_oferta(texto, frozenset())
    numeros_sem_fonte(texto, texto)
    numeros_com_unidade(texto)
    valores_mal_formatados(texto, "EN-US")

    assert time.perf_counter() - inicio < 5


def test_valor_segue_o_formato_do_idioma():
    texto = "US$ 1,348.00, US$ **17,40**, US$\u2800 2.500, 17,4 dollars e US$ 49"

    assert valores_mal_formatados(texto, "PT-BR") == ["1,348.00", "17,4"]
    assert valores_mal_formatados(texto, "EN-US") == ["17,40", "2.500", "17,4"]
    with pytest.raises(KeyError):
        valores_mal_formatados("sem valor", "en")
