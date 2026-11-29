from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from athena.ferramentas.contratos import EntradaFicha, SaidaFicha
from athena.ferramentas.ficha import lake_ficha_pedido
from athena.identificacao.pedidos import Estorno, Item
from tests.lake_falso import T0, LakeFalso, grupo

FRONT, UPSELL = "AAAA1111", "BBBB2222"


def item(codigo=FRONT, cobrado="364.66", base="348.00"):
    return Item(codigo=codigo, comprado_em=T0, cobrado_usd=cobrado, sem_taxas_usd=base)


def estorno(valor, codigo=FRONT, imposto="0", tipo="refund"):
    return Estorno(codigo=codigo, tipo=tipo, valor_usd=valor, imposto_usd=imposto)


def comprado(quando):
    return item().model_copy(update={"comprado_em": quando})


def pedido(itens=None, estornos=(), gateway="buygoods", id_grupo="G1"):
    itens = tuple(itens if itens is not None else [item()])
    novo = {"itens": itens, "estornos": tuple(estornos), "gateway": gateway}
    return grupo(id_grupo, "ana@exemplo.com", codigos=(FRONT, UPSELL)).model_copy(update=novo)


def ficha(codigo=FRONT, **dados):
    return lake_ficha_pedido(EntradaFicha(codigo=codigo), LakeFalso(pedido(**dados))).ficha


def test_base_e_a_soma_sem_taxas_e_o_cobrado_fica_separado():
    renovacao = item(f"{FRONT}-B01", "10.10", "9.05")

    lida = ficha(itens=[item(), renovacao])

    assert lida.valor_sem_taxas_usd == Decimal("357.05")
    assert lida.valor_cobrado_usd == Decimal("374.76")
    assert (lida.base_incompleta, lida.desfecho) == (False, "sem_estorno")
    assert (lida.codigo, lida.plataforma) == (FRONT, "buygoods")
    assert all(isinstance(v, Decimal) for v in (lida.valor_sem_taxas_usd, lida.estornado_usd))


def test_ficha_do_upsell_nao_soma_o_pedido_principal():
    dados = {"itens": [item(), item(UPSELL, "50", "45")], "estornos": [estorno("364.66")]}

    do_upsell, do_front = ficha(UPSELL, **dados), ficha(FRONT, **dados)

    assert (do_upsell.valor_cobrado_usd, do_upsell.valor_sem_taxas_usd) == (50, 45)
    assert (do_upsell.estornado_usd, do_upsell.desfecho) == (0, "sem_estorno")
    assert (do_front.estornado_usd, do_front.desfecho) == (Decimal("364.66"), "estorno_total")


def test_codigo_que_so_existe_no_item_acha_a_ficha():
    so_no_item = pedido([item(UPSELL.lower(), "50", "45")]).model_copy(update={"codigos": ()})

    saida = lake_ficha_pedido(EntradaFicha(codigo=UPSELL), LakeFalso(so_no_item))

    assert (saida.status, saida.ficha.valor_cobrado_usd) == ("encontrada", 50)
    assert so_no_item.codigos_com_itens == so_no_item.compra().codigos == (UPSELL.lower(),)


def test_codigo_do_grupo_soma_todos_os_itens():
    assert ficha("G1", itens=[item(), item(UPSELL, "50", "45")]).valor_cobrado_usd == Decimal(
        "414.66"
    )


def test_grupo_com_pedido_sem_item_marca_incompleta():
    lida = ficha("G1", itens=[item()])

    assert (lida.base_incompleta, lida.valor_sem_taxas_usd) == (True, 348)
    assert ficha(FRONT, itens=[item()]).base_incompleta is False


@pytest.mark.parametrize("id_grupo", ["G1", UPSELL])
def test_pedido_do_grupo_sem_item_nao_soma_os_outros(id_grupo):
    lida = ficha(UPSELL, itens=[item()], estornos=[estorno("364.66")], id_grupo=id_grupo)

    assert (lida.base_incompleta, lida.valor_sem_taxas_usd, lida.valor_cobrado_usd) == (True, 0, 0)
    assert (lida.estornado_usd, lida.desfecho) == (0, "sem_estorno")


@pytest.mark.parametrize("base", [None, "400", "-1"])
def test_item_sem_base_valida_usa_o_cobrado_e_marca_incompleta(base):
    lida = ficha(itens=[item(), item(FRONT, "20", base)])

    assert lida.base_incompleta is True
    assert lida.valor_sem_taxas_usd == Decimal("368.00")


def test_base_zero_conhecida_nao_e_incompleta_e_pedido_sem_item_e():
    assert ficha(itens=[item(base="0")]).base_incompleta is False
    sem_item = ficha(itens=[])
    assert (sem_item.base_incompleta, sem_item.valor_sem_taxas_usd) == (True, 0)


@pytest.mark.parametrize(
    ("valores", "desfecho"),
    [
        ([], "sem_estorno"),
        (["0.01"], "estorno_parcial"),
        (["78.99"], "estorno_parcial"),
        (["79"], "estorno_com_restocking"),
        (["40.50", "40.50"], "estorno_com_restocking"),
        (["81.01"], "estorno_parcial"),
        (["99.49"], "estorno_parcial"),
        (["99.50"], "estorno_total"),
        (["150"], "estorno_total"),
        (["0"], "sem_estorno"),
        (["-20"], "sem_estorno"),
        (["30", "-30"], "sem_estorno"),
    ],
)
def test_desfecho_sai_da_parte_estornada(valores, desfecho):
    assert ficha(itens=[item(cobrado="100")], estornos=map(estorno, valores)).desfecho == desfecho


def test_estorno_soma_o_imposto_e_o_sem_codigo_conta():
    lida = ficha(
        itens=[item(cobrado="100"), item(UPSELL)],
        estornos=[estorno("70", imposto="5.50"), estorno("4", codigo=None)],
    )

    assert (lida.estornado_usd, lida.desfecho) == (Decimal("79.50"), "estorno_com_restocking")


def test_cobrado_zero_com_estorno_nao_divide_por_zero():
    assert ficha(itens=[item(cobrado="0", base="0")], estornos=[estorno("5")]).desfecho == (
        "estorno_parcial"
    )


@pytest.mark.parametrize("tipo", ["chargeback", "alerta_chargeback", "CHARGEBACK_REVERSAL"])
def test_disputa_em_qualquer_item_vale_para_o_pedido_todo(tipo):
    disputa = estorno("1", codigo=UPSELL, tipo=tipo)

    lida = ficha(itens=[item(), item(UPSELL)], estornos=[estorno("364.66"), disputa])

    assert lida.desfecho == "disputa"


def test_garantia_vai_ate_60_dias_da_compra_no_dia_de_nova_york():
    de_madrugada = comprado(datetime(2026, 10, 2, 2, tzinfo=UTC))
    depois = comprado(datetime(2026, 10, 20, 12, tzinfo=UTC))

    assert ficha().garantia_ate == date(2026, 11, 30)
    assert ficha(itens=[de_madrugada]).garantia_ate == date(2026, 11, 30)
    assert ficha(itens=[depois, item()]).garantia_ate == date(2026, 11, 30)
    assert ficha(itens=[]).garantia_ate == date(2026, 11, 24)


@pytest.mark.parametrize("ano", [1, 9999])
def test_data_da_compra_absurda_deixa_a_garantia_vazia(ano):
    absurdo = comprado(datetime(ano, 1 if ano == 1 else 12, 1, tzinfo=UTC))

    assert ficha(itens=[absurdo]).garantia_ate is None


@pytest.mark.parametrize("codigo", [UPSELL, f" #{UPSELL.lower()}-B01"])
def test_estorno_de_outro_pedido_sem_item_nao_entra(codigo):
    assert ficha(itens=[item()], estornos=[estorno("50", codigo=codigo)]).estornado_usd == 0


def test_codigo_da_entrada_e_normalizado():
    lida = ficha(" #aaaa1111-b01", itens=[item(FRONT.lower()), item(UPSELL)])

    assert (lida.codigo, lida.valor_cobrado_usd) == (FRONT, Decimal("364.66"))


def test_item_sem_codigo_nao_soma_no_pedido_e_marca_incompleta():
    itens = [item(), item(UPSELL), item(None, "20", "18")]

    do_pedido, do_grupo = ficha(itens=itens), ficha("G1", itens=itens)

    assert (do_pedido.base_incompleta, do_pedido.valor_sem_taxas_usd) == (True, 348)
    assert (do_grupo.base_incompleta, do_grupo.valor_sem_taxas_usd) == (False, 714)


def test_codigo_vazio_nao_consulta_e_codigo_desconhecido_nao_vira_ficha():
    lake = LakeFalso(pedido())

    assert lake_ficha_pedido(EntradaFicha(codigo=" # "), lake).status == "nao_encontrada"
    assert lake.pedidos == []
    assert lake_ficha_pedido(EntradaFicha(codigo="CCCC3333"), lake).status == "nao_encontrada"


def test_mesmo_codigo_em_duas_plataformas_e_ambiguo_ate_dizer_qual():
    lake = LakeFalso(pedido(), pedido(gateway="clickbank"))

    assert lake_ficha_pedido(EntradaFicha(codigo=FRONT), lake).status == "ambigua"
    escolhida = lake_ficha_pedido(EntradaFicha(codigo=FRONT, plataforma="clickbank"), lake)
    assert escolhida.ficha.plataforma == "clickbank"
    outra = lake_ficha_pedido(EntradaFicha(codigo=FRONT, plataforma="ClickBank"), lake)
    assert outra.status == "nao_encontrada"


@pytest.mark.parametrize("plataforma", ["", "  "])
def test_plataforma_vazia_e_recusada(plataforma):
    with pytest.raises(ValidationError):
        EntradaFicha(codigo=FRONT, plataforma=plataforma)


def test_repr_da_ficha_nao_mostra_o_codigo():
    entrada = EntradaFicha(codigo=FRONT)

    assert FRONT not in repr(entrada) + repr(lake_ficha_pedido(entrada, LakeFalso(pedido())))


def test_status_e_ficha_nao_se_contradizem():
    with pytest.raises(ValidationError, match="encontrada exige ficha"):
        SaidaFicha(status="encontrada")
    with pytest.raises(ValidationError, match="encontrada exige ficha"):
        SaidaFicha(status="ambigua", ficha=ficha())


def test_falha_do_lake_sobe():
    class LakeQuebrado:
        def buscar(self, chaves):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        lake_ficha_pedido(EntradaFicha(codigo=FRONT), LakeQuebrado())
