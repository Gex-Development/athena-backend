from datetime import UTC, datetime

import pytest

from athena.ferramentas.contratos import EntradaRastreio, SaidaRastreio
from athena.ferramentas.rastreio import lake_rastreio
from athena.lake.executor import FalhaLake
from athena.lake.rastreios import RastreiosDoLake
from tests.athena_falso import erro_aws
from tests.lake_linhas import LakeComLinhas, conferir_leitura
from tests.lake_memoria import CLIENTE, OUTRO, LakeEmMemoria, compra, dia, envio

ENVIO = {
    "id_cliente": CLIENTE,
    "id_transacao_gateway": "AAAA1111",
    "id_fulfillment": "f1",
    "ds_tracking": "RASTREIO1",
    "nm_transportadora": "USPS",
    "cd_status_entrega": "processado",
    "dt_fulfillment_utc": "2026-11-03 10:00:00.000000",
}
VAZIO = dict.fromkeys(ENVIO)
NAO_ENVIADO = VAZIO | {
    "id_cliente": CLIENTE,
    "id_transacao_gateway": "AAAA1111",
    "id_fulfillment": "f0",
    "cd_status_entrega": "nao_processado",
}


def buscar(*linhas, codigo="AAAA1111", plataforma="buygoods"):
    lake = LakeComLinhas(*linhas)
    entrada = EntradaRastreio(codigo=codigo, plataforma=plataforma)
    return lake_rastreio(entrada, RastreiosDoLake(lake)).rastreios, lake


def test_busca_so_na_plataforma_com_parametros_e_filtro_de_dia():
    _, lake = buscar(ENVIO, codigo="#aaaa1111-B01", plataforma=" BuyGoods ")

    assert lake.parametros == ["'buygoods'", "'AAAA1111'", "'AAAA1111'"]
    conferir_leitura(lake.sql, lake.parametros)


def test_devolve_o_envio_com_os_campos_do_lake():
    [rastreio], _ = buscar(ENVIO, ENVIO)

    assert (rastreio.codigo_rastreio, rastreio.transportadora) == ("RASTREIO1", "USPS")
    assert rastreio.enviado_em == datetime(2026, 11, 3, 10, tzinfo=UTC)
    assert (rastreio.status, rastreio.entregue_em) == ("processado", None)


def test_envio_sem_data_com_rastreio_vem_antes_do_nao_enviado():
    sem_data = ENVIO | {"dt_fulfillment_utc": None, "nm_transportadora": "nao_identificada"}

    enviado, parado = buscar(NAO_ENVIADO, sem_data)[0]

    assert (enviado.codigo_rastreio, enviado.transportadora) == ("RASTREIO1", None)
    assert (parado.status, parado.codigo_rastreio) == ("nao_processado", None)


def test_codigo_do_item_nao_traz_o_envio_dos_outros_do_grupo():
    sem_envio = VAZIO | {"id_cliente": CLIENTE, "id_transacao_gateway": "AAAA1111-B002"}
    outro = ENVIO | {"id_transacao_gateway": "AAAA2222", "id_fulfillment": "f2"}

    assert buscar(sem_envio, outro)[0] == []
    assert len(buscar(sem_envio, outro, codigo="GRUPO1")[0]) == 1


def na_prata(*linhas, codigo="AAAA1111"):
    saida = RastreiosDoLake(LakeEmMemoria(*linhas)).rastreios(codigo, "buygoods")
    return [achado.codigo_rastreio for achado in saida.rastreios]


def test_item_sem_envio_com_o_codigo_do_grupo_nao_traz_o_envio_de_outro_item():
    do_grupo = {"id_grupo_pedido": "AAAA1111"}
    outro = compra(id_transacao="t2", id_transacao_gateway="AAAA2222", **do_grupo)
    linhas = compra(**do_grupo), outro, envio(id_transacao="t2")

    assert na_prata(*linhas) == []
    assert na_prata(*linhas, codigo="AAAA2222") == ["RASTREIO1"]


@pytest.mark.parametrize("codigo", ["AAAA1111", "aaaa1111-B003", "GRUPO1"])
def test_traz_so_o_envio_da_transacao_do_codigo_na_plataforma(codigo):
    de_fora = [
        compra(id_transacao="t2", id_transacao_gateway="Z", id_grupo_pedido="G2"),
        compra(id_transacao="t3", cd_gateway="cartpanda"),
        envio(id_transacao="t2", id_fulfillment="f2", ds_tracking="DE OUTRO PEDIDO"),
        envio(id_transacao="t3", id_fulfillment="f3", ds_tracking="DE OUTRA PLATAFORMA"),
    ]

    assert na_prata(compra(fl_teste=None), envio(), *de_fora, codigo=codigo) == ["RASTREIO1"]


@pytest.mark.parametrize("troca", [{"fl_teste": 1}, {"dt_dia": dia(402)}])
def test_pedido_de_teste_ou_antigo_fica_fora(troca):
    assert na_prata(compra(**troca), envio()) == []


@pytest.mark.parametrize(("quando", "rastreios"), [(None, ["RASTREIO1"]), (dia(402), [])])
def test_envio_sem_dia_entra_e_o_antigo_fica_fora(quando, rastreios):
    assert na_prata(compra(), envio(dt_dia=quando)) == rastreios


def test_separa_pedido_nao_achado_de_pedido_sem_envio():
    lake = RastreiosDoLake(LakeEmMemoria(compra()))

    assert lake.rastreios("ZZZZ9999", "buygoods") == SaidaRastreio(situacao="pedido_nao_achado")
    assert lake.rastreios("AAAA1111", "buygoods") == SaidaRastreio(situacao="pedido_achado")


def test_codigo_de_grupo_com_varios_clientes_nao_traz_envio_de_ninguem():
    de_outro = compra(id_transacao="t2", id_transacao_gateway="AAAA2222", id_cliente=OUTRO)
    envios = envio(), envio(id_transacao="t2", id_fulfillment="f2", ds_tracking="DE OUTRO")

    lake = RastreiosDoLake(LakeEmMemoria(compra(), de_outro, *envios))

    assert lake.rastreios("GRUPO1", "buygoods") == SaidaRastreio(situacao="dois_clientes")
    assert na_prata(compra(), de_outro, *envios) == ["RASTREIO1"]


@pytest.mark.parametrize("codigo", ["' OR 1=1 --", "AÇÃO1", "#"])
def test_codigo_fora_do_padrao_nao_consulta(codigo):
    rastreios, lake = buscar(ENVIO, codigo=codigo)

    assert (rastreios, lake.falso.pedidos) == ([], [])


def test_falha_do_lake_sobe_e_nao_vira_sem_envio():
    lake = LakeComLinhas(ENVIO)
    lake.falso.estados = [erro_aws("InternalServerException", 500)]

    with pytest.raises(FalhaLake, match="InternalServerException"):
        RastreiosDoLake(lake).rastreios("AAAA1111", "buygoods")
