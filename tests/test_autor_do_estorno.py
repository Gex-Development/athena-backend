import json
import logging
from datetime import datetime, timedelta
from hashlib import sha256

import pytest
from pydantic import ValidationError

from athena.identificacao import autor as modulo
from athena.identificacao.autor import (
    Autoria,
    Nota,
    autor_da_nota,
    autor_pela_nota,
    classificar_notas,
    nomes_dos_agentes,
)
from athena.identificacao.resumo import EstornoDatado, Venda, com_autores, montar_resumo
from tests.lake_falso import T0
from tests.test_resumo_do_pedido import ANTES, DA_ANA, NotasFalsas, VendasFalsas, achado, item

AGENTES = ("Agente Exemplo - RET",)
GEX = nomes_dos_agentes(AGENTES)
DEPOIS = T0 + timedelta(hours=1)
ONTEM = ANTES - timedelta(days=1)
TEXTOS = {
    "gex": "canceled by Agente Exemplo (Customer Manager system)",
    "logicall": "x refunded by Martin (Refund commission)",
    "buygoods": "canceled by Pessoa Qualquer (Customer Manager system)",
    "self_service": "canceled by Customer (Self-service lookup)",
    "disputa": "canceled by Customer (System - (MerchantDispute-RDR))",
}


def nota(texto, criada_em=ANTES, codigo="AAAA1111", assinante="System"):
    return Nota(codigo=codigo, criada_em=criada_em, texto=texto, assinante=assinante)


def estorno(valor="100", feito_em=ANTES, tipo="refund_total", codigo="AAAA1111"):
    return EstornoDatado(valor_usd=valor, feito_em=feito_em, tipo=tipo, codigo=codigo)


def venda(*estornos, gateway="buygoods", id_grupo="AAAA1111", cobrado="100"):
    return Venda(gateway=gateway, id_grupo=id_grupo, itens=(item(cobrado),), estornos=estornos)


def resumir(vendas, notas=None):
    do_caso = DA_ANA.model_copy(update={"gateway": vendas[0].gateway})
    autoria = Autoria(notas, AGENTES) if notas else None
    return montar_resumo(achado(do_caso), T0, VendasFalsas(*vendas), autoria)


def feito_antes(*estornos, notas=None, **campos):
    fonte = None if notas is None else NotasFalsas(*notas)
    [pedido] = resumir([venda(*estornos, **campos)], fonte)["orders"]
    return pedido["refund_done_before_contact"]


DISPUTAS = ("(ET)", "(VE)", "(CBN)", "(System - (RDR))", "CBNA", "CB911A", "chargeback")
PLATAFORMA = ("Customer Victoria", "Customer Katie", "Agent Victoria", "Customer Product Returned")
PLATAFORMA += ("Customer (Agent lookup)", "System blacklisting", "Save the Sale chargeback")


@pytest.mark.parametrize(
    ("texto", "assinante", "esperado"),
    [
        *((f"refunded by System {codigo}", "Logicall", "disputa") for codigo in DISPUTAS),
        *((f"canceled by {quem}", "Logicall", "buygoods") for quem in PLATAFORMA),
        ("canceled by ", None, "buygoods"),
        (TEXTOS["disputa"], "System", "disputa"),
        ("Order refunded by System (PP)", "System", "buygoods"),
        ("Customer opted for partial refund through Save the Sale", "System", "buygoods"),
        (TEXTOS["self_service"], "Logicall", "self_service"),
        ("x refunded by Martin (Refund commission)", "Martin", "logicall"),
        ("x refunded by MARTIN  (Refund commission)", "System", "logicall"),
        ("partial refund", "logicall", "logicall"),
        (TEXTOS["gex"], "Agente Exemplo", "gex"),
        ("refunded by  AGÊNTE   exemplo (x)", "System", "gex"),
        ("canceled by Agente Exemplo Dois (x)", "Agente Exemplo", "buygoods"),
        ("canceled by Customer TestOrder", "Logicall", "sem_informacao"),
    ],
)
def test_quem_estornou_pela_nota(texto, assinante, esperado):
    assert autor_da_nota(texto, assinante, GEX) == esperado


def test_ex_agente_da_gex_pelo_hash_do_nome(monkeypatch):
    assert len(modulo.EX_AGENTES) == 4
    ex_agente = sha256(b"antiga pessoa").hexdigest()
    monkeypatch.setattr(modulo, "EX_AGENTES", modulo.EX_AGENTES | {ex_agente})

    assert autor_da_nota("canceled by Antiga  Pessoa (x)", "System", GEX) == "gex"
    assert autor_da_nota("canceled by Outra Pessoa (x)", "System", GEX) == "buygoods"


def test_nome_do_agente_perde_o_time_e_o_acento():
    nomes = nomes_dos_agentes(["Agênte Um - BKO", "Dois  Nomes", "Três - Equipe", ""])

    assert nomes == {"agente um", "dois nomes", "tres - equipe"}


@pytest.mark.parametrize("agentes", [(), ("", "日本")])
def test_sem_a_lista_de_agentes_a_gex_viraria_buygoods(agentes):
    with pytest.raises(ValueError, match="agentes"):
        Autoria(NotasFalsas(), agentes)


def test_nota_que_nao_mexe_no_dinheiro_fica_fora():
    sem_acao = [nota("customer called about the order"), nota(""), nota(None)]

    assert classificar_notas(sem_acao, GEX) == ()


@pytest.mark.parametrize(
    "acao",
    [
        "canceled by x",
        "refunded by x",
        "partial refund",
        "save the sale",
        "chargeback",
        "merchantdispute",
        "blacklisting",
    ],
)
def test_toda_nota_de_acao_sobre_o_dinheiro_entra(acao):
    assert len(classificar_notas([nota(acao)], GEX)) == 1


@pytest.mark.parametrize("ordem", [1, -1])
def test_autor_pela_data_mais_proxima(ordem):
    notas = [nota(TEXTOS["self_service"]), nota(TEXTOS["gex"], ANTES - timedelta(days=90))]
    classificadas = classificar_notas(notas[::ordem], GEX)

    assert autor_pela_nota("AAAA1111", ANTES, classificadas) == "self_service"
    assert autor_pela_nota("AAAA1111", ANTES - timedelta(days=60), classificadas) == "gex"


@pytest.mark.parametrize(
    ("codigo", "esperado"),
    [
        ("AAAA1111-B001", "gex"),
        ("AAAA1111-B002", "logicall"),
        ("AAAA1111", "logicall"),
        (" aaaa1111 ", "logicall"),
        ("BBBB2222", None),
        ("-B001", None),
        ("", None),
        (None, None),
    ],
)
def test_nota_do_mesmo_codigo_e_depois_do_pedido_base(codigo, esperado):
    notas = [
        nota(TEXTOS["logicall"], ANTES, "AAAA1111"),
        nota(TEXTOS["gex"], DEPOIS, "AAAA1111-B001"),
        nota(TEXTOS["gex"], ANTES, "-X1"),
    ]

    assert autor_pela_nota(codigo, ANTES, classificar_notas(notas, GEX)) == esperado


def test_nota_sem_data_perde_para_a_nota_com_data():
    notas = classificar_notas([nota(TEXTOS["gex"], None), nota(TEXTOS["disputa"], DEPOIS)], GEX)

    assert autor_pela_nota("AAAA1111", ANTES, notas) == "disputa"
    assert autor_pela_nota("AAAA1111", None, notas) == "gex"


@pytest.mark.parametrize("autor", TEXTOS)
def test_logicall_e_gex_nao_contam_como_feito_antes(autor):
    esperado = autor in ("buygoods", "self_service", "disputa")

    assert feito_antes(estorno(), notas=[nota(TEXTOS[autor])]) is esperado


@pytest.mark.parametrize(
    ("gateway", "tipo", "esperado"),
    [
        ("buygoods", "refund_total", False),
        ("buygoods", "chargeback_total", True),
        ("buygoods", None, False),
        ("clickbank", "refund_total", False),
        ("cartpanda", "alerta_chargeback", True),
    ],
)
def test_sem_nota_so_a_disputa_conta(gateway, tipo, esperado):
    codigo = "BBBB2222" if gateway == "buygoods" else "AAAA1111"
    notas = [nota(TEXTOS["buygoods"], codigo=codigo)]

    assert feito_antes(estorno(tipo=tipo), notas=notas, gateway=gateway) is esperado
    assert feito_antes(estorno(tipo=tipo), gateway=gateway) is esperado


def test_nota_da_buygoods_nao_vale_para_outra_plataforma():
    notas = classificar_notas([nota(TEXTOS["buygoods"])], GEX)
    [sem_nota] = com_autores(venda(estorno(), gateway="clickbank"), notas).estornos

    assert sem_nota.autor == "sem_informacao"


@pytest.mark.parametrize("texto", [TEXTOS["logicall"], "canceled by Customer TestOrder"])
def test_chargeback_segue_a_nota_do_pedido(texto):
    assert feito_antes(estorno(tipo="chargeback_total"), notas=[nota(texto)]) is False


@pytest.mark.parametrize(
    ("estornos", "esperado"),
    [
        ([estorno("60"), estorno("40", ONTEM)], False),
        ([estorno("100"), estorno("1", ONTEM)], False),
        ([estorno(None, ONTEM)], False),
        ([estorno("100"), estorno("1", DEPOIS, codigo="CCCC3333")], True),
        ([estorno("100"), estorno("1", None, codigo="CCCC3333")], None),
        ([estorno("60"), estorno("40", None, codigo="CCCC3333")], False),
        ([estorno("60"), estorno("40", None)], None),
        ([estorno("10"), estorno("20", None)], False),
        ([estorno("10"), estorno(None, None)], None),
        ([estorno("100", None, codigo="CCCC3333")], False),
        ([estorno("60"), estorno(None), estorno("1", None, codigo="CCCC3333")], None),
    ],
)
def test_todos_os_estornos_anteriores_precisam_ser_de_fora(estornos, esperado):
    notas = [
        nota(TEXTOS["buygoods"]),
        nota(TEXTOS["logicall"], ONTEM),
        nota(TEXTOS["gex"], codigo="CCCC3333"),
    ]

    assert feito_antes(*estornos, notas=notas) is esperado


@pytest.mark.parametrize(("autor", "esperado"), [("gex", False), ("buygoods", None)])
def test_com_valor_cobrado_desconhecido_o_autor_ainda_pode_responder(autor, esperado):
    assert feito_antes(estorno(), notas=[nota(TEXTOS[autor])], cobrado=None) is esperado


def test_uma_consulta_so_com_os_codigos_buygoods_do_caso():
    fonte = NotasFalsas()
    do_caso = venda(estorno(codigo="A1-B001"), estorno(codigo="A2"), estorno(codigo=None))
    outra = venda(estorno(codigo="DDDD4444"), id_grupo="DDDD4444")

    resumir([do_caso, outra], fonte)

    assert fonte.pedidos == [frozenset({"A1-B001", "A2"})]


@pytest.mark.parametrize(
    "vendida",
    [
        venda().model_copy(update={"estornos": None}),
        venda(estorno(codigo=None)),
        venda(estorno(codigo="  ")),
        venda(estorno(), gateway="clickbank"),
    ],
)
def test_sem_estorno_buygoods_as_notas_nao_sao_consultadas(vendida):
    resumir([vendida], fonte := NotasFalsas())

    assert fonte.pedidos == []


def test_falha_da_fonte_de_notas_sobe_como_veio():
    class Fora:
        def buscar(self, codigos):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        resumir([venda(estorno())], Fora())


def test_texto_da_nota_e_nomes_nao_saem_do_calculo(caplog):
    caplog.set_level(logging.DEBUG)
    sigilosa = nota("canceled by Pessoa Sigilosa (segredo)", assinante="Assinante Sigiloso")
    fonte = NotasFalsas(sigilosa)

    resumo = resumir([venda(estorno())], fonte)

    classificadas = classificar_notas([sigilosa], GEX)
    assert sigilosa.model_dump().keys() == {"codigo", "criada_em"}
    vistos = [repr(sigilosa), str(sigilosa), repr(classificadas)]
    vistos += [repr(Autoria(fonte, AGENTES)), json.dumps(resumo), caplog.text]
    for texto in vistos:
        for dado in ("Sigilos", "segredo", "Agente Exemplo", "agente exemplo", "AAAA1111"):
            assert dado not in texto, dado


@pytest.mark.parametrize(
    ("criada_em", "texto"), [(datetime(2026, 9, 1), "segredo"), (ANTES, ["segredo"])]
)
def test_erro_de_nota_invalida_nao_mostra_o_conteudo(criada_em, texto):
    with pytest.raises(ValidationError) as erro:
        nota(texto, criada_em)

    assert "segredo" not in str(erro.value)
