import json
from dataclasses import replace
from datetime import timedelta, timezone
from functools import partial

import httpx
import pytest

from athena.ia import openrouter
from athena.ia.estruturado import ErroSemResposta
from athena.ia.openrouter import ErroFormato, ErroModelo
from athena.identificacao import vinculo
from athena.identificacao.identificar import Conversa, Vinculo, identificar
from athena.identificacao.pedidos import Item
from athena.identificacao.resolucao import Contato
from athena.identificacao.vinculo import perguntar_vinculo
from athena.sensor import consulta
from athena.sensor.estado import Msg
from tests.jev_falso import JevFalso, JevLento
from tests.lake_falso import T0, LakeFalso, grupo

ANA = "ana@exemplo.com"
FALAS = [Msg("cliente", "2026-10-01T12:00:00Z", "order AAAA1111, ana@exemplo.com")]
CITADA, COMPRA = grupo("AAAA1111", ANA), grupo("ML9", ANA, 30)
GRANDE = httpx.Response(400, text="max_tokens_exceeded")


def sim(valor):
    return {"type": "noul", "noul": valor}


def perguntar(jev, compra=COMPRA, falas=FALAS):
    return perguntar_vinculo(jev.sensor(), 7, falas, "email", "produto-x", compra)


def test_pergunta_so_o_vinculo_sobre_a_conversa_mascarada_e_aquela_compra():
    jev = JevFalso(sim(0.9))
    item = Item(codigo="ML9", tipo="front", produto="Sono", comprado_em=T0, cobrado_usd="100.00001")
    extra = item.model_copy(update={"tipo": "upsell_1", "comprado_em": T0 + timedelta(hours=1)})
    sem_nome = extra.model_copy(update={"tipo": None, "produto": None, "cobrado_usd": 50})
    de_madrugada = COMPRA.comprado_em.replace(hour=1).astimezone(timezone(timedelta(hours=-5)))
    campos = {"itens": (extra, item, sem_nome), "comprado_em": de_madrugada}

    assert perguntar(jev, COMPRA.model_copy(update=campos)) == Vinculo(0.9, 0.01)
    [pedido] = jev.pedidos
    [(codigo, pergunta)] = pedido["questions"].items()
    assert (codigo, pergunta["type"]) == ("vinculo_pedido", "noul")
    assert set(pergunta["criteria"]) == {"true", "false"}
    assert "about this order" in pergunta["instructions"]
    assert (pedido["session_id"], pedido["model"]) == ("conv-7", "typesafe/jev-1.13")
    assert pedido["provider"]["zdr"] is True
    estado, sono = pedido["state"], "Sono (US$ 100.00)"
    assert (estado["channel"], estado["inbox_product"]) == ("email", "produto-x")
    assert estado["order_summary"] == {
        "identified": True,
        "product": "produto-x",
        "purchase_date": "2026-09-01",
        "value_usd": 250.0,
        "items": 3,
        "line_items": [f"front: {sono}", f"upsell_1: {sono}", "(US$ 50.00)"],
        "platform": "buygoods",
    }
    enviado = json.dumps(pedido)
    assert "[ORDER], [EMAIL]" in enviado
    assert not any(x in enviado for x in (ANA, "AAAA1111", "ML9", COMPRA.id_cliente))


def test_compra_sem_itens_vai_com_valor_desconhecido_e_nao_zero():
    jev = JevFalso(sim(0.2))

    assert perguntar(jev).prob == 0.2
    resumo = jev.pedidos[0]["state"]["order_summary"]
    assert (resumo["value_usd"], resumo["items"], resumo["line_items"]) == (None, None, None)


@pytest.mark.parametrize("custo", [None, -1, float("nan")])
def test_custo_desconhecido_ou_invalido_nao_vira_zero(custo):
    jev = JevFalso(sim(0.2), custo=custo)
    if custo is not None:
        jev.responder = lambda _: httpx.Response(
            200,
            text=json.dumps({"answers": {"vinculo_pedido": sim(0.2)}, "usage": {"cost": custo}}),
        )
    assert perguntar(jev) == Vinculo(0.2, None)


def test_sem_resposta_e_erro_com_o_custo_e_sem_texto_do_cliente():
    with pytest.raises(ErroSemResposta, match="o Jev não respondeu") as erro:
        perguntar(JevFalso(None))
    assert erro.value.custo_usd == 0.01
    assert not any(x in str(erro.value) for x in ("AAAA1111", ANA, "ML9"))


@pytest.mark.parametrize(
    ("resposta", "tipo"),
    [
        (sim(1.5), ErroFormato),
        (httpx.Response(500), ErroModelo),
        (httpx.ReadTimeout("x"), ErroModelo),
    ],
)
def test_falha_do_jev_sobe(monkeypatch, resposta, tipo):
    monkeypatch.setattr(openrouter.time, "sleep", lambda _: None)
    with pytest.raises(tipo):
        perguntar(JevFalso(resposta, resposta))


def test_conversa_grande_e_relida_encolhida_dentro_do_orcamento(monkeypatch):
    jev = JevLento((12, GRANDE), (12, GRANDE), (4, GRANDE))
    for modulo in (openrouter, vinculo):
        monkeypatch.setattr(modulo, "time", jev)
    with pytest.raises(ErroModelo):
        perguntar(jev, falas=[replace(FALAS[0], texto="x" * 3000)] * 60)
    assert jev.agora == consulta.ORCAMENTO
    assert len(jev.pedidos[1]["state"]["conversation"]) < 60


def test_identificar_com_o_jev_so_deixa_entrar_a_confirmada_e_soma_o_custo():
    antiga = grupo("ML8", ANA, 40)
    jev = JevFalso(sim(0.2), sim(0.9))
    conversa = Conversa(FALAS, T0, (Contato(ANA),))
    pergunta = partial(perguntar_vinculo, jev.sensor(), 7, FALAS, "email", None)

    achado = identificar(conversa, LakeFalso(CITADA, COMPRA, antiga), pergunta)

    assert [(p.grupo.id_grupo, p.regra, p.prob_vinculo) for p in achado.pedidos] == [
        ("ML9", "na_janela_confirmado", 0.9),
        ("AAAA1111", "citado", None),
    ]
    assert achado.uso.custo_usd == pytest.approx(0.02)
