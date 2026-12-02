from datetime import UTC, datetime
from decimal import Decimal

import pytest

from athena.ferramentas.contratos import EntradaBuscaPedido
from athena.ferramentas.pedidos import procurar
from athena.identificacao.chaves import hash_do_email
from athena.identificacao.identificar import Identificacao, PedidoIdentificado
from athena.identificacao.resumo import montar_resumo
from athena.lake.pedidos import PedidosDoLake
from athena.lake.vendas import VendasDoLake
from tests.lake_linhas import EVENTO, UPSELL, LakeComLinhas, conferir_leitura, linha
from tests.lake_memoria import CLIENTE, OUTRO, LakeEmMemoria, compra, evento
from tests.test_lake_pedidos_reais import CHAVES

GRUPO = ("buygoods", "GRUPO1")
CONTATO = datetime(2026, 11, 10, tzinfo=UTC)


def buscar(*linhas, grupos=frozenset({GRUPO}), clientes=frozenset({CLIENTE})):
    lake = LakeComLinhas(*linhas)
    return VendasDoLake(lake).buscar(grupos, clientes), lake


def test_busca_por_grupo_e_cliente_com_parametros():
    _, lake = buscar(grupos={GRUPO, ("cartpanda", "d'x")}, clientes={CLIENTE})

    assert lake.parametros == [f"'{CLIENTE}'", "'buygoods GRUPO1'", "'cartpanda d''x'"]
    conferir_leitura(lake.sql, lake.parametros)


def test_sem_grupo_nem_cliente_nao_consulta():
    vendas, lake = buscar(linha(), grupos=frozenset(), clientes=frozenset())

    assert (vendas, lake.falso.pedidos) == ([], [])


def test_monta_a_venda_com_itens_e_estornos_datados():
    [venda], _ = buscar(linha(), linha(UPSELL, EVENTO))

    assert (venda.chave, venda.cobrado_usd, venda.devolucao) == (GRUPO, Decimal(165), None)
    assert venda.comprada_em == datetime(2026, 11, 1, 12, tzinfo=UTC)
    [estorno] = venda.estornos
    assert (estorno.codigo, estorno.total_usd, estorno.disputa) == ("AAAA2222", Decimal(22), False)
    assert estorno.feito_em == datetime(2026, 11, 5, 8, tzinfo=UTC)


def test_venda_consultada_sem_evento_e_venda_sem_estorno():
    [venda], _ = buscar(linha())

    assert venda.estornos == ()


@pytest.mark.parametrize(
    ("grupos", "clientes", "codigos"),
    [
        ({GRUPO}, set(), {"AAAA1111"}),
        ({GRUPO}, {CLIENTE}, {"AAAA1111"}),
        (set(), {OUTRO}, {"BBBB1111"}),
        ({GRUPO}, {CLIENTE, OUTRO}, {"AAAA1111", "BBBB1111"}),
        ({("cartpanda", "GRUPO1")}, set(), {"CCCC1111"}),
    ],
)
def test_venda_traz_so_o_que_e_da_pessoa(grupos, clientes, codigos):
    de_outro = {"id_transacao": "t2", "id_transacao_gateway": "BBBB1111", "id_cliente": OUTRO}
    de_fora = {"id_transacao": "t3", "id_transacao_gateway": "CCCC1111", "cd_gateway": "cartpanda"}
    lake = LakeEmMemoria(
        compra(),
        compra(**de_outro, cd_tipo_item="upsell_1"),
        compra(**de_fora, id_cliente="e"),
        evento(id_transacao="t2"),
    )

    vendas = VendasDoLake(lake).buscar(frozenset(grupos), frozenset(clientes))

    assert {item.codigo for venda in vendas for item in venda.itens} == codigos
    assert {e.codigo for venda in vendas for e in venda.estornos} == codigos & {"BBBB1111"}


def test_resumo_nao_leva_compra_de_outra_pessoa_do_grupo():
    ana, bia = (hash_do_email(f"{nome}@exemplo.com") for nome in ("ana", "bia"))
    da_bia = {"id_cliente": bia, "nm_produto": "DA BIA", "vl_coletado_usd": 55}
    lake = LakeEmMemoria(
        compra(id_cliente=ana, vl_coletado_usd=300, nm_produto="DA ANA"),
        compra(id_transacao="t2", id_transacao_gateway="A2", cd_tipo_item="upsell_1", **da_bia),
        compra(id_transacao="t3", id_transacao_gateway="B1", id_grupo_pedido="G2", **da_bia),
    )

    def resumo(nome):
        entrada = EntradaBuscaPedido(email=f"{nome}@exemplo.com")
        _, achada, _ = procurar(entrada, PedidosDoLake(lake), CONTATO)
        return montar_resumo(achada, CONTATO, VendasDoLake(lake))

    assert "DA ANA" not in str(resumo("bia")) and "DA BIA" not in str(resumo("ana"))
    assert resumo("ana")["orders"][0]["charged_usd"] == 300.0
    assert resumo("bia")["customer_purchase_history"]["total_spent_usd"] == 110.0


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("vl_coletado_usd", None),
        ("vl_evento_usd", None),
        ("vl_evento_iva_usd", None),
        ("vl_evento_usd", "-110.00"),
    ],
)
def test_valor_desconhecido_ou_estorno_negativo_continua_desconhecido(campo, valor):
    [venda], _ = buscar(linha(EVENTO, {campo: valor}))

    totais = [venda.cobrado_usd, venda.estornos[0].total_usd]
    assert totais.count(None) == 1


@pytest.mark.parametrize("flag", ["0", "false", "1", "true", None])
def test_so_flag_zero_ou_falsa_deixa_a_data_do_estorno(flag):
    [venda], _ = buscar(linha(EVENTO, {"fl_data_aproximada": flag}))

    assert (venda.estornos[0].feito_em is not None) is (flag in ("0", "false"))


def test_estorno_sem_data_fica_sem_data():
    [venda], _ = buscar(linha(EVENTO, {"dt_evento_utc": None}))

    assert venda.estornos[0].feito_em is None


def test_resumo_do_caso_com_a_fonte_real():
    linhas = linha(), linha(UPSELL, EVENTO)
    [grupo] = PedidosDoLake(LakeComLinhas(*linhas)).buscar(CHAVES)
    pedido = PedidoIdentificado(grupo, "contato", "unico_do_cliente", False, None)
    achada = Identificacao("encontrado", (pedido,), 1, None, (CLIENTE,))

    resumo = montar_resumo(achada, CONTATO, VendasDoLake(LakeComLinhas(*linhas)))

    [do_caso] = resumo["orders"]
    assert (do_caso["charged_usd"], do_caso["refunded_usd"]) == (165.0, 22.0)
    assert (do_caso["status"], do_caso["dispute"]) == ("estorno_parcial", False)
    assert [item["type"] for item in do_caso["items"]] == ["main purchase", "upsell 1"]
    assert resumo["customer_purchase_history"]["total_spent_usd"] == 165.0
