from decimal import Decimal

import pytest
from briefing_falso import briefing

from athena.ferramentas.contratos import Oferta
from athena.redator.briefing import PedidoDoBriefing
from athena.redator.pedidos import conferir_dono, conferir_oferta, pedido_da_oferta, pendencia

PEDIDO = PedidoDoBriefing(
    codigo="A1BZ2C3D",
    dono="Mr. José Sample <jose@exemplo.com>",
    valor_sem_taxas_usd=Decimal("1348"),
)
OFERTA = Oferta(percentual=Decimal("0.05"), valor_usd=Decimal("67.40"), base_usd=Decimal("1348.00"))
SEGUNDO = PEDIDO.model_copy(
    update={"codigo": "A4EZ5F6G", "tipo": "upsell 1", "valor_sem_taxas_usd": Decimal("348")}
)
TERCEIRO = SEGUNDO.model_copy(update={"codigo": "A7HZ8J9K", "tipo": "Upgrade"})
DOWNSELL = SEGUNDO.model_copy(update={"codigo": "A2LZ3M4N", "tipo": "downsell 1"})
RENOVACAO = PEDIDO.model_copy(update={"codigo": "A1BZ2C3D-B1"})
CERQUILHA = PEDIDO.model_copy(update={"codigo": "#"})


@pytest.mark.parametrize(
    ("pedidos", "citado", "codigo"),
    [
        ([PEDIDO], None, "A1BZ2C3D"),
        ([PEDIDO, SEGUNDO], None, "A4EZ5F6G"),
        ([PEDIDO, SEGUNDO], " #a1bz2c3d-B1.", "A1BZ2C3D"),
        ([PEDIDO, SEGUNDO], " ", "A4EZ5F6G"),
        ([PEDIDO, SEGUNDO, DOWNSELL], None, "A4EZ5F6G"),
        ([PEDIDO, DOWNSELL], None, None),
        ([PEDIDO, RENOVACAO], "a1bz2c3d-b1", "A1BZ2C3D-B1"),
        ([RENOVACAO, PEDIDO], "A1BZ2C3D", "A1BZ2C3D"),
        ([PEDIDO, RENOVACAO], "A1BZ2C3D-B2", None),
        ([PEDIDO, PEDIDO], "A1BZ2C3D", None),
        ([CERQUILHA, PEDIDO], "#", None),
        ([PEDIDO], "A9ZZ9999", None),
        ([PEDIDO, SEGUNDO, TERCEIRO], None, None),
        ([], None, None),
    ],
)
def test_oferta_e_do_pedido_indicado_ou_do_upsell(pedidos, citado, codigo):
    caso = briefing(pedidos=pedidos, pedido_a_cancelar=citado, oferta=OFERTA)

    pedido = pedido_da_oferta(caso)

    assert (pedido and pedido.codigo) == codigo


def test_oferta_sem_pedido_certo_para_antes_de_escrever():
    ambiguo = briefing(pedidos=[SEGUNDO, TERCEIRO], oferta=OFERTA)
    trocado = briefing(pedidos=[PEDIDO, SEGUNDO], oferta=OFERTA)

    assert "de qual pedido" in pendencia(ambiguo)
    assert "a oferta certa" in pendencia(trocado)
    assert pendencia(briefing(pedidos=[PEDIDO, SEGUNDO])) is None
    assert pendencia(briefing(pedidos=[PEDIDO], oferta=OFERTA)) is None
    assert conferir_oferta(briefing(oferta=OFERTA)) is None
    sem_valor = PEDIDO.model_copy(update={"valor_sem_taxas_usd": None})
    assert conferir_oferta(briefing(pedidos=[sem_valor], oferta=OFERTA)) is None
    assert pendencia(briefing(pedidos=[PEDIDO], pedido_a_cancelar="A9ZZ9999")) is None


@pytest.mark.parametrize(
    ("cliente", "dono"),
    [
        ("Jose", "Mr. José Sample <outro@exemplo.com>"),
        ("SAMPLE, Jose", "sample"),
        ("Jose Sample", None),
        ("Jose Sample", "compras@exemplo.com"),
        ("Mr.", "Maria Outra"),
        ("Jose Sample", "Sr. da"),
        ("Li Жан", "ЖАН Ли"),
    ],
)
def test_mesmo_cliente_ou_dono_desconhecido_passa(cliente, dono):
    caso = briefing(cliente=cliente, pedidos=[PEDIDO.model_copy(update={"dono": dono})])

    assert conferir_dono(caso) is None


COLADOS = [f"Maria{s}jose@exemplo.com" for s in "<[(:|/;,='!"]


@pytest.mark.parametrize(
    "dono",
    ["Maria Outra", "Mr. Outro", "Жан", "राम", '"Maria"jose@exemplo.com', *COLADOS],
)
def test_pedido_de_outra_pessoa_e_recusado_sem_mostrar_o_nome(dono):
    outro = PEDIDO.model_copy(update={"dono": dono, "codigo": "A9ZZ9999"})

    falta = conferir_dono(briefing(cliente="Mr. Jose Sample", pedidos=[PEDIDO, outro]))

    assert falta.startswith("o pedido A9ZZ9999 está no nome de outra pessoa.")
    assert dono not in falta
    assert "Sample" not in falta


@pytest.mark.parametrize(
    ("cliente", "dono"),
    [
        ("Jose da Silva", "Maria da Costa"),
        ("John Sample III", "Mary Outra III"),
        ("Jose Silva Neto", "Maria Costa Neto"),
        ("Señor Jose", "Senora Maria"),
        ("Jose＠exemplo.com Silva", "Maria＠exemplo.com Costa"),
    ],
)
def test_particula_tratamento_sufixo_ou_email_igual_nao_prova_que_e_a_mesma_pessoa(cliente, dono):
    outro = PEDIDO.model_copy(update={"dono": dono})

    assert conferir_dono(briefing(cliente=cliente, pedidos=[outro]))


def test_dono_e_conferido_antes_da_oferta():
    outro = PEDIDO.model_copy(update={"dono": "Maria Outra", "valor_sem_taxas_usd": Decimal(1)})

    assert "outra pessoa" in pendencia(briefing(pedidos=[outro], oferta=OFERTA))
