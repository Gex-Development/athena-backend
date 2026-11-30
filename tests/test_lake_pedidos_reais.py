import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from athena.ferramentas.contratos import EntradaBuscaPedido, EntradaFicha
from athena.ferramentas.ficha import lake_ficha_pedido
from athena.ferramentas.pedidos import lake_buscar_pedido
from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.pedidos import Chaves
from athena.lake.pedidos import PedidosDoLake
from tests.lake_memoria import CLIENTE, OUTRO, LakeEmMemoria, cadastro, compra, evento, produto

AGORA = datetime(2026, 11, 20, tzinfo=UTC)
CHAVES = Chaves(clientes=frozenset({CLIENTE}))
TELEFONE = hash_do_telefone("+1 (205) 555-0100")
UPSELL = {
    "id_transacao": "t2",
    "id_transacao_gateway": "AAAA2222",
    "dt_transacao_utc": "2026-11-01 12:05:00",
    "cd_tipo_item": "upsell_1",
    "vl_coletado_usd": 55,
    "vl_iva_usd": 5,
    "vl_frete_cobrado_usd": 0,
}


def buscar(*linhas, chaves=CHAVES):
    lake = LakeEmMemoria(*linhas)
    return PedidosDoLake(lake).buscar(chaves), lake


def test_toda_chave_vai_como_parametro():
    codigos = {"#bbbb1111-B01", "BBBB2222"}

    _, lake = buscar(chaves=Chaves(clientes={CLIENTE}, telefones={TELEFONE}, codigos=codigos))

    do_codigo = ["BBBB1111", "BBBB2222"]
    [(sql, parametros)] = lake.pedidos
    assert parametros == [CLIENTE, TELEFONE, *do_codigo, *do_codigo]
    assert not any(parametro in sql for parametro in parametros)


@pytest.mark.parametrize(
    "chaves",
    [{"clientes": {CLIENTE}}, {"telefones": {TELEFONE}}, {"codigos": {"aaaa1111-B002"}},
     {"codigos": {"GRUPO1"}}],
)  # fmt: skip
def test_cada_chave_acha_o_grupo_dela_e_nenhum_outro(chaves):
    de_outro = compra(
        id_grupo_pedido="GRUPO2", id_transacao="t9", id_transacao_gateway="Z", id_cliente=OUTRO
    )
    cadastros = cadastro(), cadastro(id_cliente=OUTRO, ds_telefone="2055550199")

    grupos, _ = buscar(compra(), de_outro, *cadastros, chaves=Chaves(**chaves))

    assert [grupo.id_grupo for grupo in grupos] == ["GRUPO1"]


@pytest.mark.parametrize("codigos", [set(), {"' OR 1=1 --"}, {"AÇÃO1"}, {"X" * 65}])
def test_sem_chave_aceita_nao_consulta(codigos):
    grupos, lake = buscar(compra(), chaves=Chaves(codigos=codigos))

    assert (grupos, lake.pedidos) == ([], [])


def test_monta_o_grupo_com_itens_e_estornos_sem_repetir():
    disputa = evento(id_evento="e2", id_transacao="t2", cd_tipo_evento="alerta_chargeback")
    cadastros = cadastro(), cadastro(id_cliente=OUTRO)

    [grupo], _ = buscar(compra(**UPSELL), compra(), evento(), disputa, *cadastros, produto())

    assert grupo.chave == ("buygoods", "GRUPO1")
    assert (grupo.id_cliente, grupo.produto) == (CLIENTE, "Produto X")
    assert grupo.comprado_em == datetime(2026, 11, 1, 12, tzinfo=UTC)
    assert grupo.codigos == ("AAAA1111", "AAAA2222")
    assert (grupo.telefone, grupo.clientes_no_telefone) == (TELEFONE, 2)
    principal, upsell = grupo.itens
    assert (principal.tipo, principal.produto) == ("front", "Produto X - 6 potes")
    assert (principal.cobrado_usd, principal.sem_taxas_usd) == (Decimal(110), Decimal(90))
    assert (upsell.codigo, upsell.tipo, upsell.fonte_trafego) == ("AAAA2222", "upsell_1", None)
    assert [(e.tipo, e.total_usd, e.disputa) for e in grupo.estornos] == [
        ("refund_parcial", Decimal(22), False),
        ("alerta_chargeback", Decimal(22), True),
    ]


def test_cada_plataforma_e_grupo_sai_separado():
    grupos, _ = buscar(compra(), compra(cd_gateway="cartpanda"), compra(id_grupo_pedido="GRUPO2"))

    assert len({grupo.chave for grupo in grupos}) == 3


def test_produto_e_primeiro_codigo_vem_do_item_principal():
    antes = compra(**UPSELL | {"dt_transacao_utc": "2026-10-31 00:00:00"}, nm_produto="Y")

    [grupo], _ = buscar(compra(), antes)

    assert (grupo.codigos, grupo.produto) == (("AAAA1111", "AAAA2222"), "Produto X - 6 potes")
    assert grupo.comprado_em == datetime(2026, 10, 31, tzinfo=UTC)


def test_grupo_de_varios_clientes_sai_so_com_o_que_e_do_dono():
    antes = UPSELL | {"dt_transacao_utc": "2026-10-31 00:00:00", "id_cliente": OUTRO}
    de_outro = compra(**antes), evento(id_evento="e2", id_transacao="t2")
    sem_cliente = compra(id_transacao="t3", id_cliente=None)

    [grupo], _ = buscar(*de_outro, compra(), evento(), sem_cliente)

    assert grupo.comprado_em == datetime(2026, 11, 1, 12, tzinfo=UTC)
    assert (grupo.codigos, len(grupo.itens)) == (("AAAA1111",), 1)
    assert [estorno.codigo for estorno in grupo.estornos] == ["AAAA1111"]


@pytest.mark.parametrize(
    "chaves",
    [{"codigos": {"AAAA2222"}}, {"codigos": {"GRUPO1"}}, {"clientes": {OUTRO}}],
)
def test_chave_de_outro_cliente_do_grupo_nao_abre_o_caso_do_dono(chaves):
    do_grupo = compra(), compra(**UPSELL, id_cliente=OUTRO)

    assert buscar(*do_grupo, chaves=Chaves(**chaves))[0] == []
    [do_dono], _ = buscar(*do_grupo, chaves=Chaves(codigos={"AAAA1111"}))
    assert do_dono.id_cliente == CLIENTE


def test_codigo_com_sufixo_do_dono_responde_em_grupo_de_varios_clientes():
    do_grupo = compra(id_transacao_gateway="AAAA1111-B001"), compra(**UPSELL, id_cliente=OUTRO)

    [grupo], _ = buscar(*do_grupo, chaves=Chaves(codigos={"aaaa1111"}))

    assert grupo.id_cliente == CLIENTE


def test_sem_item_principal_o_dono_e_o_primeiro_item_com_cliente():
    sem_cliente = compra(id_cliente=None, cd_tipo_item=None)
    do_outro = UPSELL | {"id_transacao": "t3", "dt_transacao_utc": "2026-11-01 12:09:00"}

    [grupo], _ = buscar(sem_cliente, compra(**UPSELL), compra(**do_outro, id_cliente=OUTRO))

    assert (grupo.id_cliente, grupo.codigos) == (CLIENTE, ("AAAA2222",))


def test_sem_item_principal_sem_tipo_e_sem_cadastro():
    [grupo], _ = buscar(compra(cd_tipo_item=None))
    [sem_dono], _ = buscar(
        compra(id_cliente=None, cd_tipo_item=None), chaves=Chaves(codigos={"AAAA1111"})
    )

    assert (grupo.id_cliente, grupo.itens[0].tipo) == (CLIENTE, None)
    assert (grupo.telefone, grupo.clientes_no_telefone) == (None, None)
    assert sem_dono.id_cliente == ""


def test_frete_desconhecido_deixa_a_base_incompleta():
    lake = LakeEmMemoria(compra(vl_frete_cobrado_usd=None))

    saida = lake_ficha_pedido(EntradaFicha(codigo="AAAA1111"), PedidosDoLake(lake))

    assert saida.ficha.base_incompleta


@pytest.mark.parametrize(
    ("da_venda", "do_evento"),
    [
        ({"vl_coletado_usd": None}, {}),
        ({}, {"vl_evento_usd": None}),
        ({}, {"vl_evento_iva_usd": None}),
        ({}, {"vl_evento_usd": -110, "cd_tipo_evento": "refund_total"}),
        ({}, {"vl_evento_iva_usd": -2}),
    ],
)
def test_valor_desconhecido_ou_estorno_negativo_derruba_a_busca(da_venda, do_evento):
    with pytest.raises(ValidationError) as falha:
        buscar(compra(**da_venda), evento(**do_evento))
    assert "AAAA1111" not in str(falha.value) and CLIENTE not in str(falha.value)


def test_busca_e_ficha_com_a_fonte_real(caplog):
    dono, telefone = hash_do_email("ana@exemplo.com"), hash_do_telefone("+1 (205) 555-0100")
    vendas = compra(id_cliente=dono), compra(**UPSELL, id_cliente=dono)
    sem_imposto = evento(id_transacao="t2", vl_evento_iva_usd=0)
    lake = LakeEmMemoria(*vendas, cadastro(id_cliente=dono), sem_imposto)
    entrada = EntradaBuscaPedido(email=" Ana@Exemplo.com ", telefone="2055550100")

    with caplog.at_level(logging.DEBUG):
        busca = lake_buscar_pedido(entrada, PedidosDoLake(lake), AGORA)
        pedido = EntradaFicha(codigo="AAAA2222", plataforma="buygoods")
        ficha = lake_ficha_pedido(pedido, PedidosDoLake(lake)).ficha

    assert busca.status == "encontrado"
    assert lake.pedidos[0][1] == [dono, telefone]
    assert (ficha.valor_cobrado_usd, ficha.valor_sem_taxas_usd) == (Decimal(55), Decimal(50))
    assert (ficha.estornado_usd, ficha.desfecho) == (Decimal(20), "estorno_parcial")
    assert not any(texto in caplog.text for texto in (dono, telefone, "AAAA", "exemplo"))
