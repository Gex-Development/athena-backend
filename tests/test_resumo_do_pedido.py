import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from athena.ferramentas.classificar import classificar_conversa
from athena.ferramentas.contratos import EntradaClassificacao
from athena.identificacao.autor import Autoria, Nota
from athena.identificacao.identificar import Identificacao, PedidoIdentificado
from athena.identificacao.resumo import (
    EstornoDatado,
    ItemVendido,
    Venda,
    montar_resumo,
    tipo_do_item,
)
from athena.sensor.estado import montar
from tests.jev_falso import CATALOGO, JevFalso, escolha
from tests.lake_falso import T0, grupo

ANA, BIA = "ana@exemplo.com", "bia@exemplo.com"
DA_ANA = grupo("AAAA1111", ANA, codigos=("AAAA1111", "CCCC3333"), telefone="5551234567")
ANTES, DEPOIS = T0 - timedelta(hours=1), T0 + timedelta(days=1)


class VendasFalsas:
    def __init__(self, *vendas):
        self.vendas, self.pedidos = vendas, []

    def buscar(self, grupos, clientes):
        self.pedidos.append((grupos, clientes))
        return self.vendas


class NotasFalsas:
    def __init__(self, *notas):
        self.notas, self.pedidos = notas, []

    def buscar(self, codigos):
        self.pedidos.append(codigos)
        return self.notas


NOTA = Nota(codigo="AAAA1111", criada_em=ANTES, texto="canceled by Customer Victoria")
AUTORIA = Autoria(NotasFalsas(NOTA), ("Agente Exemplo",))


def item(valor="100", dias_antes=6, **campos):
    cobrado = None if valor is None else Decimal(valor)
    quando = T0 - timedelta(days=dias_antes)
    return ItemVendido(**{"comprado_em": quando, "cobrado_usd": cobrado, "tipo": "front"} | campos)


def estorno(valor="100", feito_em=ANTES, tipo="refund_total", imposto="0"):
    return EstornoDatado(
        codigo="AAAA1111", valor_usd=valor, imposto_usd=imposto, feito_em=feito_em, tipo=tipo
    )


def venda(*itens, id_grupo="AAAA1111", **campos):
    return Venda(gateway="buygoods", id_grupo=id_grupo, itens=itens or (item(),), **campos)


def achado(*grupos):
    pedidos = [PedidoIdentificado(g, "contato", "citado", False, None) for g in grupos]
    return Identificacao("encontrado", tuple(pedidos))


def resumir(*vendas, grupos=(DA_ANA,), quando=T0):
    return montar_resumo(achado(*grupos), quando, VendasFalsas(*vendas), AUTORIA)


def pedido(*itens, **campos):
    return resumir(venda(*itens, **campos))["orders"][0]


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("front", "main purchase"),
        ("upsell_1", "upsell 1"),
        ("up1", "upsell 1"),
        ("upsell", "upsell"),
        ("up", "up"),
        ("dw_", "dw_"),
        ("upsell_", "upsell_"),
        ("downsell_2", "downsell 2"),
        ("dw2", "downsell 2"),
        ("bump", "bump"),
        ("upgrade_1", "upgrade_1"),
        ("", None),
        (None, None),
    ],
)
def test_tipo_do_item(codigo, esperado):
    assert tipo_do_item(codigo) == esperado


def completo():
    principal = item("59.906", produto="produto-x", fonte_trafego="afiliado")
    extra = item("40", 5, tipo="upsell_1", produto="produto-y", fonte_trafego="sms_monetizacao")
    do_caso = venda(extra, principal, estornos=(), devolucao="rastreio_informado")
    antiga = venda(item("10", 90, tipo=None), id_grupo="BBBB2222")
    return resumir(do_caso, antiga)


def test_resumo_completo_com_itens_em_ordem_e_historico():
    itens = [
        {
            "type": "main purchase",
            "product": "produto-x",
            "amount_usd": 59.91,
            "date": "2026-09-25",
            "traffic_source": "afiliado",
        },
        {
            "type": "upsell 1",
            "product": "produto-y",
            "amount_usd": 40.0,
            "date": "2026-09-26",
            "traffic_source": "sms_monetizacao",
        },
    ]
    sem_dados = dict.fromkeys(("type", "product", "traffic_source"))
    antigo = [sem_dados | {"amount_usd": 10.0, "date": "2026-07-03"}]
    assert completo() == {
        "identified": True,
        "orders": [
            {
                "platform": "buygoods",
                "purchase_date": "2026-09-25",
                "days_before_first_customer_message": 6,
                "items": itens,
                "charged_usd": 99.91,
                "refunded_usd": 0.0,
                "status": "sem_estorno",
                "dispute": False,
                "refund_done_before_contact": False,
                "return_status": "rastreio_informado",
            }
        ],
        "customer_purchase_history": {
            "first_purchase": "2026-07-03",
            "orders": 2,
            "total_spent_usd": 109.91,
            "traffic_sources": ["afiliado", "sms_monetizacao"],
            "recent_orders": [
                {"platform": "buygoods", "linked": False, "date": "2026-07-03", "items": antigo},
                {"platform": "buygoods", "linked": True, "date": "2026-09-25", "items": itens},
            ],
        },
    }


@pytest.mark.parametrize("status", ["ambiguo", "sem_chave", "sem_grupo_na_janela"])
def test_sem_pedido_diz_o_motivo_e_nao_consulta(status):
    fonte = VendasFalsas(venda())

    assert montar_resumo(Identificacao(status), T0, fonte) == {
        "identified": False,
        "reason": status,
    }
    assert fonte.pedidos == []


def sem_pedido(*vendas):
    fonte = VendasFalsas(*vendas)
    clientes = (DA_ANA.id_cliente, grupo("BBBB2222", BIA).id_cliente)
    achada = Identificacao("sem_grupo_na_janela", clientes=clientes)
    return montar_resumo(achada, T0, fonte), fonte.pedidos, clientes


def test_cliente_achado_sem_pedido_na_janela_leva_o_historico():
    resumo, pedidos, clientes = sem_pedido(venda(item("10")), venda(id_grupo="BBBB2222"))

    assert pedidos == [(frozenset(), frozenset(clientes))]
    historico = resumo.pop("customer_purchase_history")
    assert resumo == {"identified": False, "reason": "sem_grupo_na_janela"}
    assert (historico["orders"], historico["total_spent_usd"]) == (2, 110.0)
    assert [compra["linked"] for compra in historico["recent_orders"]] == [False, False]
    sem_venda = {"identified": False, "reason": "sem_grupo_na_janela"}
    assert sem_pedido()[0] == sem_venda


def test_com_pedido_o_historico_busca_tambem_os_outros_cadastros_do_cliente():
    da_bia, fonte = grupo("BBBB2222", BIA), VendasFalsas()
    achada = replace(achado(DA_ANA), clientes=(da_bia.id_cliente,))

    assert montar_resumo(achada, T0, fonte)["identified"] is True
    clientes = frozenset((DA_ANA.id_cliente, da_bia.id_cliente))
    assert fonte.pedidos == [(frozenset((DA_ANA.chave,)), clientes)]


def test_uma_consulta_com_os_grupos_e_os_clientes_do_caso():
    da_bia = grupo("BBBB2222", BIA)
    sem_cliente = grupo("DDDD4444", ANA).model_copy(update={"id_cliente": ""})
    fonte = VendasFalsas()

    montar_resumo(achado(DA_ANA, da_bia, sem_cliente), T0, fonte)

    [(grupos, clientes)] = fonte.pedidos
    assert grupos == {DA_ANA.chave, da_bia.chave, sem_cliente.chave}
    assert clientes == {DA_ANA.id_cliente, da_bia.id_cliente}


def test_venda_que_o_lake_nao_devolveu_fica_desconhecida():
    resumo = resumir()

    conhecidos = {"platform": "buygoods", "purchase_date": "2026-09-25"}
    conhecidos["days_before_first_customer_message"] = 6
    assert resumo["orders"][0].items() >= conhecidos.items()
    demais = {v for campo, v in resumo["orders"][0].items() if campo not in conhecidos}
    assert (demais, "customer_purchase_history" in resumo) == ({None}, False)


def test_valor_desconhecido_nunca_vira_zero():
    resumo = resumir(venda(item(None), item("30"), estornos=(estorno(None),)))

    [do_caso] = resumo["orders"]
    assert [i["amount_usd"] for i in do_caso["items"]] == [None, 30.0]
    campos = ("charged_usd", "refunded_usd", "status", "refund_done_before_contact")
    assert [do_caso[campo] for campo in campos] == [None] * 4
    assert do_caso["dispute"] is False
    assert resumo["customer_purchase_history"]["total_spent_usd"] is None


def test_zero_do_banco_continua_zero():
    do_caso = pedido(item("0"), estornos=(estorno("0"),))

    assert (do_caso["charged_usd"], do_caso["refunded_usd"]) == (0.0, 0.0)
    assert (do_caso["status"], do_caso["refund_done_before_contact"]) == ("sem_estorno", None)
    assert pedido(item("0"), estornos=(estorno("5"),))["status"] is None


def test_estornos_nao_consultados_sao_diferentes_de_nenhum_estorno():
    campos = ("refunded_usd", "status", "dispute", "refund_done_before_contact")
    sem_consulta, nenhum = pedido(), pedido(estornos=())

    assert [sem_consulta[c] for c in campos] == [None] * 4
    assert [nenhum[c] for c in campos] == [0.0, "sem_estorno", False, False]


@pytest.mark.parametrize(
    ("estornos", "esperado"),
    [
        ([estorno("100")], True),
        ([estorno("99.495")], True),
        ([estorno("99.494")], False),
        ([estorno("60"), estorno("40")], True),
        ([estorno("60"), estorno("40", DEPOIS)], False),
        ([estorno("100", T0)], False),
        ([estorno("100", DEPOIS)], False),
        ([estorno("92", imposto="8")], True),
        ([estorno("100", tipo="chargeback_total")], True),
        ([estorno("100", None)], None),
        ([estorno("60"), estorno(None)], None),
        ([estorno("60", imposto=None)], None),
        ([estorno("100"), estorno(None), estorno("1", None)], True),
        ([estorno("60"), estorno(None, DEPOIS)], False),
    ],
)
def test_reembolso_feito_antes_do_cliente_escrever(estornos, esperado):
    assert pedido(estornos=estornos)["refund_done_before_contact"] is esperado


def test_reembolso_de_pedido_com_valor_desconhecido_fica_desconhecido():
    do_caso = pedido(item(None), estornos=[estorno("100")])

    assert (do_caso["refund_done_before_contact"], do_caso["status"]) == (None, None)
    assert do_caso["refunded_usd"] == 100.0


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        ("0", "sem_estorno"),
        ("0.001", "estorno_parcial"),
        ("78.994", "estorno_parcial"),
        ("78.995", "estorno_com_restocking"),
        ("80", "estorno_com_restocking"),
        ("81.005", "estorno_com_restocking"),
        ("81.006", "estorno_parcial"),
        ("99.494", "estorno_parcial"),
        ("99.495", "estorno_total"),
    ],
)
def test_desfecho_do_dinheiro(valor, esperado):
    assert pedido(estornos=[estorno(valor, DEPOIS)])["status"] == esperado


def test_alerta_de_chargeback_e_disputa_mesmo_sem_valor():
    do_caso = pedido(estornos=[estorno(None, DEPOIS, "alerta_chargeback")])

    assert (do_caso["dispute"], do_caso["status"]) == (True, "disputa")
    assert do_caso["refunded_usd"] is None


@pytest.mark.parametrize("tipo", [None, ""])
def test_estorno_sem_tipo_pode_ser_disputa(tipo):
    sem_tipo = estorno("100", DEPOIS, tipo)

    do_caso = pedido(estornos=[sem_tipo])
    com_disputa = pedido(estornos=[sem_tipo, estorno("1", DEPOIS, "chargeback_total")])

    assert (do_caso["dispute"], do_caso["status"], do_caso["refunded_usd"]) == (None, None, 100.0)
    assert (com_disputa["dispute"], com_disputa["status"]) == (True, "disputa")


@pytest.mark.parametrize(
    ("imposto", "esperado"), [("46.27", ("estorno_total", 707.27)), (None, (None, None))]
)
def test_imposto_do_estorno_entra_na_conta(imposto, esperado):
    do_caso = pedido(item("707.27"), estornos=[estorno("661.00", DEPOIS, imposto=imposto)])

    assert (do_caso["status"], do_caso["refunded_usd"]) == esperado


def test_historico_detalha_as_15_mais_recentes_e_soma_todas():
    vendas = [venda(item("2", 100 - n), id_grupo=f"G{n}") for n in range(20)]

    historico = resumir(*reversed(vendas), vendas[0])["customer_purchase_history"]

    datas = [compra["date"] for compra in historico["recent_orders"]]
    assert (historico["orders"], historico["total_spent_usd"]) == (20, 40.0)
    assert (len(datas), datas) == (15, sorted(datas))
    assert (historico["first_purchase"], datas[0]) == ("2026-06-23", "2026-06-28")


@pytest.mark.parametrize(
    ("horas", "dias"), [(-1, 0), (0, 0), (1, -1), (19, -1), (30, -1), (60, -2)]
)
def test_compra_depois_da_mensagem_sai_negativa_mesmo_no_mesmo_dia(horas, dias):
    quando = datetime(2026, 9, 30, 1, tzinfo=UTC)
    depois = venda(item(comprado_em=quando + timedelta(hours=horas)))

    [do_caso] = resumir(depois, quando=quando)["orders"]

    assert do_caso["days_before_first_customer_message"] == dias


def test_mesmo_codigo_em_outra_plataforma_nao_e_o_pedido_do_caso():
    outra = venda().model_copy(update={"gateway": "clickbank"})

    historico = resumir(outra)["customer_purchase_history"]

    assert [compra["linked"] for compra in historico["recent_orders"]] == [False]


def test_datas_saem_em_utc():
    quando = datetime(2026, 9, 30, 22, tzinfo=timezone(timedelta(hours=-5)))
    tarde = venda(item(comprado_em=quando))

    [do_caso] = resumir(tarde, quando=quando + timedelta(days=2))["orders"]

    assert do_caso["purchase_date"] == "2026-10-01"
    assert do_caso["days_before_first_customer_message"] == 2


def test_dados_do_cliente_nao_entram_no_resumo_nem_no_repr():
    com_codigo = venda(item(codigo="AAAA1111"), estornos=[estorno()])
    fonte = VendasFalsas(com_codigo)

    texto = json.dumps(montar_resumo(achado(DA_ANA), T0, fonte)) + repr(com_codigo)

    for dado in ("AAAA1111", "CCCC3333", DA_ANA.id_cliente, DA_ANA.telefone, ANA):
        assert dado not in texto


@pytest.mark.parametrize("valor", ["1E400", "-1E400", "100000.01", "99999.995", "-99999.995"])
def test_numero_que_nao_cabe_no_contrato_ou_na_mascara_sai_desconhecido(valor):
    do_caso = pedido(item(valor), estornos=[])

    assert (do_caso["charged_usd"], do_caso["items"][0]["amount_usd"]) == (None, None)
    assert pedido(item("99999.99"))["charged_usd"] == 99999.99


@pytest.mark.parametrize("valor", ["NaN", "Infinity"])
def test_numero_nao_finito_e_recusado(valor):
    with pytest.raises(ValidationError):
        item(valor)


def test_venda_sem_item_e_primeira_mensagem_sem_fuso_sao_recusadas():
    with pytest.raises(ValidationError):
        Venda(gateway="buygoods", id_grupo="A1", itens=())
    with pytest.raises(ValueError, match="fuso"):
        resumir(quando=T0.replace(tzinfo=None))


def test_falha_do_lake_sobe_como_veio():
    class Fora:
        def buscar(self, grupos, clientes):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        montar_resumo(achado(DA_ANA), T0, Fora())


@pytest.mark.parametrize(
    "resumo",
    [completo(), resumir(), resumir(venda(item("99999.99"))), sem_pedido(venda())[0]],
)
def test_resumo_chega_inteiro_ao_motivo_e_ao_submotivo(resumo):
    jev = JevFalso(escolha("Cobrança & Preço"), escolha("Achou caro"))
    fala = {"autor": "cliente", "em_utc": T0.astimezone(UTC), "texto": "extra bottles"}
    entrada = EntradaClassificacao(conversa_id=1, canal="email", falas=[fala], resumo_pedido=resumo)

    classificar_conversa(entrada, jev.sensor())

    assert entrada.resumo_pedido == resumo
    assert montar([], None, "email", None, resumo)["order_summary"] == resumo
    assert [p["state"]["order_summary"] for p in jev.pedidos] == [resumo, resumo]


def test_catalogo_cita_os_campos_do_resumo():
    historico = completo()["customer_purchase_history"]
    citados = ("order_summary", "customer_purchase_history", "traffic_source", "`linked`")

    assert "linked" in historico["recent_orders"][0]
    for nome, pergunta in CATALOGO.perguntas.items():
        if nome == "C1" or nome.startswith("C2_"):
            assert all(campo in pergunta.instrucao for campo in citados), nome
