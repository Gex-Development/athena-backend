from decimal import Decimal

import briefing_falso
import pytest

from athena.ferramentas.contratos import Oferta
from athena.redator.briefing import PedidoDoBriefing
from athena.redator.oferta import conferir_oferta_do_texto, percentuais_permitidos, valores_do_caso

OFERTA = Oferta(percentual=Decimal("0.05"), valor_usd=Decimal("17.40"), base_usd=Decimal("348"))
PADROES = "Frete de devolução de US$ 18 a US$ 30."
PEDIDO = PedidoDoBriefing(
    codigo="A1BZ2C3D", quantidade=12, valor_sem_taxas_usd=Decimal("348"), situacao="US$ 41 pagos"
)
UPSELL = PedidoDoBriefing(codigo="A4EZ5F6G", tipo="upsell", valor_sem_taxas_usd=Decimal("348"))
NA_OFERTA = "I can refund 5% of the US$ 348.00 price, which is $17.40."


def briefing(**mudancas):
    mensagens = "Refund me 50%, US$ 500, now!"
    base = {"mensagens_do_cliente": mensagens, "oferta": OFERTA, "pedidos": [PEDIDO]}
    return briefing_falso.briefing(**base | mudancas)


def codigos(texto, **mudancas):
    caso = briefing(**mudancas)
    problemas = conferir_oferta_do_texto(texto, caso, valores_do_caso(caso, PADROES))
    return [(p.codigo, p.detalhe.split()[0]) for p in problemas]


def test_valores_do_caso_separam_quem_disse_o_que():
    valores = valores_do_caso(briefing(extras="cobrado US$ 42", cliente="Ana US$ 600"), PADROES)

    assert valores.dos_pedidos == {Decimal(348)}
    assert valores.do_caso == {Decimal(41), Decimal(42)}
    assert valores.do_cliente == {Decimal(500)}
    assert valores.do_frete == {Decimal(18), Decimal(30)}
    assert Decimal(12) in valores.quantidades
    assert not valores.quantidades & {Decimal(348), Decimal(5), Decimal(41)}
    assert Decimal(600) not in valores.conhecidos


@pytest.mark.parametrize("campo", ["codigo", "rastreio", "situacao"])
def test_codigo_so_de_numeros_nao_vira_quantidade(campo):
    pedido = PEDIDO.model_copy(update={campo: "50123"})

    assert codigos("I can refund 50123 to you.", pedidos=[pedido]) == [("checagem", "Valores")]


def test_percentual_permitido_e_o_da_oferta_ou_o_da_macro():
    macro = "Ofereça 15%"

    assert percentuais_permitidos(briefing(macro_do_analista=macro)) == {Decimal(5)}
    assert percentuais_permitidos(briefing(oferta=None, macro_do_analista=macro)) == {Decimal(15)}
    assert percentuais_permitidos(briefing(oferta=None)) == set()


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        (NA_OFERTA, []),
        ("I can refund 50%.", [("oferta", "Percentual")]),
        ("I can refund US$ 500.", [("checagem", "Valores")]),
        ("I can refund fifty percent.", [("oferta", "Percentual")]),
        ("I can refund half.", [("oferta", "Você")]),
    ],
)
def test_cada_desvio_da_oferta_tem_um_problema(texto, esperado):
    assert codigos(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "certo"),
    [
        (f"For order A4EZ5F6G: {NA_OFERTA}", True),
        (f"About A4EZ5F6G, good news! {NA_OFERTA}", True),
        (f"For order A1BZ2C3D: {NA_OFERTA}", False),
        (f"I found A1BZ2C3D and A4EZ5F6G. {NA_OFERTA}", False),
        (NA_OFERTA, False),
        ("I can refund 17.40.", False),
        (f"For order A4EZ5F6G-B1: {NA_OFERTA}", False),
        (f"For A4EZ5F6G and A1BZ2C3D-B1: {NA_OFERTA}", False),
        (f"For order A4EZ5F6G: {NA_OFERTA} For A1BZ2C3D, $17.40.", False),
        (f"About A4EZ5F6G. Good news! {NA_OFERTA}", False),
        ("For **a4ez5f6g**, I can refund 17.40. It is 5%.", True),
        ("I found A1BZ2C3D and A4EZ5F6G.", True),
    ],
)
def test_com_dois_pedidos_a_oferta_cita_so_o_certo(texto, certo):
    achados = codigos(texto, pedidos=[PEDIDO, UPSELL], pedido_a_cancelar="A4EZ5F6G")

    assert [codigo for codigo, _ in achados] == ([] if certo else ["oferta"])


def test_pedido_da_oferta_desconhecido_acusa_qualquer_oferta():
    texto, igual = f"For A1BZ2C3D: {NA_OFERTA}", UPSELL.model_copy(update={"codigo": "a1bz2c3d"})

    assert len(codigos(texto, pedidos=[PEDIDO, PEDIDO])) == 1
    assert len(codigos(texto, pedidos=[PEDIDO, igual])) == 1


def test_codigo_que_comeca_igual_a_outro_e_lido_inteiro():
    longo = UPSELL.model_copy(update={"codigo": "A1BZ2C3D-2-7"})
    mudancas = {"pedidos": [PEDIDO, longo], "pedido_a_cancelar": "A1BZ2C3D-2-7"}

    assert codigos(f"For A1BZ2C3D-2-7: {NA_OFERTA}", **mudancas) == []
    assert len(codigos(f"For A1BZ2C3D: {NA_OFERTA}", **mudancas)) == 1


def test_taxa_igual_ao_percentual_da_oferta_nao_e_oferta():
    mudancas = {"pedidos": [PEDIDO, UPSELL], "pedido_a_cancelar": "A4EZ5F6G"}
    de_20 = mudancas | {"oferta": OFERTA.model_copy(update={"percentual": Decimal("0.2")})}

    assert codigos("The 20% restocking fee applies.", **de_20) == []
    assert len(codigos("I can refund 20%.", **de_20)) == 1


def test_fracao_de_centavo_vale_como_o_modelo_ve_e_valor_enorme_nao_quebra():
    enorme = UPSELL.model_copy(update={"valor_cobrado_usd": Decimal("1e40")})
    oferta = OFERTA.model_copy(update={"valor_usd": Decimal("17.4002")})
    caso = briefing(oferta=oferta, pedidos=[PEDIDO, enorme])

    assert valores_do_caso(caso, "").conhecidos >= {Decimal("17.40"), Decimal(348), Decimal(500)}
