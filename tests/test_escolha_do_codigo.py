import pytest

from athena.identificacao.escolha import escolher_codigo
from athena.identificacao.pedidos import Item
from athena.sensor.estado import Msg
from tests.lake_falso import T0, grupo

FRONT, UPSELL, OUTRO = "AAAA1111", "BBBB2222", "CCCC3333"


def pedido(*tipos, codigos=(UPSELL, f"{FRONT}-B01", FRONT), id_grupo="G1"):
    itens = tuple(
        Item(codigo=codigo, tipo=tipo, comprado_em=T0, cobrado_usd="1") for codigo, tipo in tipos
    )
    return grupo(id_grupo, "ana@exemplo.com", codigos=codigos).model_copy(update={"itens": itens})


COM_UPSELL = pedido((FRONT, "front"), (f"{FRONT}-B01", "upsell"), (UPSELL, "upsell_1"))


def escolher(*falas, alvo=COM_UPSELL, campo=None):
    return escolher_codigo(alvo, campo, [Msg(autor, "t", texto) for autor, texto in falas])


@pytest.mark.parametrize("codigo", [FRONT, UPSELL])
@pytest.mark.parametrize("campo", [None, FRONT, UPSELL])
def test_codigo_dito_pelo_cliente_vence_o_campo_e_o_agente(codigo, campo):
    falas = [("agente", f"order {FRONT} and {UPSELL}"), ("cliente", f"cancel #{codigo.lower()}")]

    assert escolher(*falas, campo=campo) == (codigo, False)


def test_codigo_do_campo_vence_o_do_agente():
    assert escolher(("agente", UPSELL), campo=f" #{FRONT.lower()}-B01") == (FRONT, False)
    assert escolher(("cliente", "cancel"), campo=f"{OUTRO}, {FRONT}") == (FRONT, False)
    assert escolher(("cliente", "cancel"), campo="G1") == (UPSELL, True)
    assert escolher(("cliente", "cancel"), campo=OUTRO) == (UPSELL, False)


@pytest.mark.parametrize("separador", [",", ";", "/", "|", " "])
def test_campo_com_dois_codigos_do_pedido_sai_incerto(separador):
    assert escolher(campo=f"{FRONT}{separador}{UPSELL}") == (UPSELL, True)


def test_codigo_curto_nao_e_procurado_no_texto_mas_vale_no_campo():
    alvo = pedido(codigos=("A123", FRONT))

    assert escolher(("cliente", f"cancel A123 and {FRONT}"), alvo=alvo) == (FRONT, False)
    assert escolher(("cliente", "cancel A123"), alvo=alvo, campo=FRONT) == (FRONT, False)
    assert escolher(alvo=alvo, campo="a123") == ("A123", False)


@pytest.mark.parametrize(
    ("autor", "texto", "codigo"),
    [
        ("cliente", f"cancel {FRONT} and {UPSELL}", UPSELL),
        ("cliente", f"cancel {FRONT}, not {UPSELL}", UPSELL),
        ("cliente", "cancel GRUPO1", UPSELL),
        ("agente", f"your order {FRONT}", FRONT),
        ("agente", f"your orders {FRONT} and {UPSELL}", UPSELL),
    ],
)
def test_escolha_que_o_cliente_nao_deixou_clara_sai_incerta(autor, texto, codigo):
    alvo = COM_UPSELL.model_copy(update={"id_grupo": "GRUPO1"})

    assert escolher((autor, texto), alvo=alvo) == (codigo, True)


@pytest.mark.parametrize(
    "citacao", [f"> order {FRONT}", f"\nOn Monday, Support wrote:\nyour order {FRONT}"]
)
def test_codigo_so_no_historico_citado_nao_e_pedido_do_cliente(citacao):
    assert escolher(("cliente", f"cancel {UPSELL}\n{citacao}")) == (UPSELL, False)
    assert escolher(("agente", f"hello\n{citacao}")) == (UPSELL, False)


@pytest.mark.parametrize("tipo", ["upsell", "up1", " Upgrade", "downsell_2", "dw"])
def test_sem_codigo_citado_escolhe_o_adicional_unico(tipo):
    alvo = pedido((FRONT, "front"), (UPSELL, tipo), codigos=(FRONT, UPSELL))

    assert escolher(("cliente", "I want to cancel"), alvo=alvo) == (UPSELL, False)


@pytest.mark.parametrize(
    ("tipos", "codigo"),
    [
        ((), UPSELL),
        (((FRONT, "front"), (UPSELL, "bump")), UPSELL),
        (((FRONT, "front"), (UPSELL, None)), UPSELL),
        (((FRONT, "front"), (OUTRO, "upsell")), UPSELL),
        (((FRONT, "up1"), (UPSELL, "down1")), UPSELL),
        (((UPSELL, " Front"), (UPSELL, "up1")), UPSELL),
    ],
)
def test_sem_adicional_unico_sai_incerta(tipos, codigo):
    assert escolher(("cliente", "I want to cancel"), alvo=pedido(*tipos)) == (codigo, True)


def test_pedido_de_um_codigo_so_nunca_e_incerto():
    renovado = pedido((FRONT, "front"), codigos=(FRONT, f"{FRONT}-B01"))

    assert escolher(("agente", FRONT), alvo=renovado) == (FRONT, False)
    assert escolher(alvo=pedido(codigos=(" ",), id_grupo="#g1")) == ("G1", False)
    assert escolher(alvo=pedido(codigos=(" ",), id_grupo=" ")) == ("", True)
