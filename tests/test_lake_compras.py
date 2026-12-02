from datetime import UTC, datetime
from decimal import Decimal

import pytest

from athena.identificacao.chaves import hash_do_telefone
from athena.identificacao.janela import normalizar_codigo
from athena.lake.compras import (
    Filtro,
    codigo_sql,
    codigos_aceitos,
    ler_compras,
    momento,
    unicas,
    valor,
)
from tests.lake_memoria import CLIENTE, OUTRO, LakeEmMemoria, cadastro, compra, dia, evento, produto

GRUPO = ("buygoods", "GRUPO1")


def filtro(*valores):
    pronto = Filtro()
    pronto.em("id_cliente IN ({})", valores)
    return pronto


def itens(grupos):
    return {chave: [li["id_transacao"] for li in linhas] for chave, linhas in grupos.items()}


def test_filtro_junta_as_partes_com_ou_e_guarda_os_valores_fora_do_sql():
    pronto = filtro("b'b", "a")
    pronto.em("id_grupo_pedido IN ({})", {"c"})
    pronto.em("id_transacao IN ({})", set())

    assert pronto.sql() == "(id_cliente IN (?, ?) OR id_grupo_pedido IN (?))"
    assert pronto.parametros == ["a", "b'b", "c"]
    assert "b'b" not in repr(pronto)


def test_traz_o_grupo_do_cliente_e_nada_de_outro_grupo_ou_plataforma():
    do_grupo = compra(), compra(id_transacao="t2", id_cliente=OUTRO, fl_teste=None)
    de_fora = (
        compra(id_transacao="t3", id_cliente=OUTRO, cd_gateway="cartpanda"),
        compra(id_transacao="t4", id_cliente=OUTRO, id_grupo_pedido="GRUPO2"),
    )

    assert itens(ler_compras(LakeEmMemoria(*do_grupo, *de_fora), filtro(CLIENTE))) == {
        GRUPO: ["t1", "t2"]
    }


@pytest.mark.parametrize("troca", [{"fl_teste": 1}, {"dt_dia": dia(402)}])
def test_pedido_de_teste_ou_antigo_nao_entra_nem_abre_o_grupo(troca):
    lake = LakeEmMemoria(compra(**troca), compra(id_transacao="t2", id_cliente=OUTRO))

    assert ler_compras(lake, filtro(CLIENTE)) == {}
    assert itens(ler_compras(lake, filtro(OUTRO))) == {GRUPO: ["t2"]}


@pytest.mark.parametrize(("frete", "sem_taxas"), [(13, "90"), (None, None)])
def test_valores_produto_e_evento_sao_os_da_transacao(frete, sem_taxas):
    de_fora = evento(id_evento="e2", id_transacao="t9"), evento(id_evento="e3", dt_dia=dia(402))
    produtos = produto(), produto(id_produto_casa="p9", nm_produto_casa="Y")
    lake = LakeEmMemoria(compra(vl_frete_cobrado_usd=frete), evento(), *de_fora, *produtos)

    [lida] = ler_compras(lake, filtro(CLIENTE))[GRUPO]

    assert (lida["vl_coletado_usd"], lida["vl_sem_taxas_usd"]) == ("110", sem_taxas)
    assert (lida["nm_produto_casa"], lida["id_evento"]) == ("Produto X", "e1")
    assert (lida["vl_evento_usd"], lida["vl_evento_iva_usd"]) == ("20", "2")


@pytest.mark.parametrize(
    "numero",
    ["+1 (205) 555-0100", "2055550100", "+442055550100", "2955550100", "2055550100x9", "123", None],
)
def test_telefone_tem_o_hash_da_identificacao_e_quantos_o_usam(numero):
    outros = cadastro(id_cliente=OUTRO), cadastro(id_cliente="e", ds_telefone="2055550199")
    lake = LakeEmMemoria(compra(), cadastro(ds_telefone=numero), *outros)

    [lida] = ler_compras(lake, filtro(CLIENTE))[GRUPO]

    esperado = hash_do_telefone(numero)
    assert (lida["telefone"], lida["clientes_no_telefone"]) == (esperado, "2" if esperado else "1")


@pytest.mark.parametrize("codigo", ["aaaa1111-B002", "AAAA1111-l1", "AAAA1111-X1"])
def test_codigo_e_comparado_como_na_identificacao(codigo):
    pronto = Filtro()
    pronto.em(f"{codigo_sql('id_transacao_gateway')} IN ({{}})", [normalizar_codigo(codigo)])
    outra = compra(id_grupo_pedido="GRUPO2", id_transacao_gateway="AAAA1111-9")

    grupos = ler_compras(LakeEmMemoria(compra(id_transacao_gateway=codigo), outra), pronto)

    assert itens(grupos) == {GRUPO: ["t1"]}


def test_sem_filtro_nao_consulta():
    lake = LakeEmMemoria(compra())

    assert (ler_compras(lake, filtro()), lake.pedidos) == ({}, [])


def test_agrupa_por_plataforma_e_grupo_em_ordem_de_data_mesmo_sem_data():
    depois = compra(id_transacao="t0", dt_transacao_utc="2026-11-01 12:05:00")
    outra = compra(id_transacao="t3", cd_gateway="cartpanda", dt_transacao_utc=None)
    eventos = evento(), evento(id_evento="e2", cd_tipo_evento="alerta_chargeback")

    grupos = ler_compras(LakeEmMemoria(depois, outra, compra(), *eventos), filtro(CLIENTE))

    assert itens(grupos) == {GRUPO: ["t1", "t1", "t0"], ("cartpanda", "GRUPO1"): ["t3"]}
    assert len(unicas(grupos[GRUPO], "id_transacao")) == 2
    assert len(unicas(grupos[GRUPO], "id_evento")) == 2


@pytest.mark.parametrize("codigo", ["' OR 1=1 --", "AÇÃO1", "A B", "", "X" * 65])
def test_codigo_fora_do_padrao_do_lake_nao_e_consultado(codigo):
    assert codigos_aceitos([codigo, "AAAA-1111_2"]) == ["AAAA-1111_2"]


def test_data_vem_em_utc_e_vazio_continua_desconhecido():
    assert momento("2026-11-01 12:00:00.000000") == datetime(2026, 11, 1, 12, tzinfo=UTC)
    assert valor("10.50") == Decimal("10.50")
    assert (momento(None), valor(None), valor("")) == (None, None, None)
