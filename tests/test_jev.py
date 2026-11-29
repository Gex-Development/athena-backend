import json

import httpx
import pytest

from athena.ia.openrouter import ErroFormato
from athena.sensor import jev
from athena.sensor.marcas import PerguntaJev

PERGUNTAS = {
    "B1": PerguntaJev("noul", "Offer?", {"true": "yes", "false": "no"}),
    "A3": PerguntaJev("choice", "Stage", {"asked_refund": "x", "other": "y"}),
}
RESPOSTAS = {
    "B1": {"type": "noul", "noul": 0.06},
    "A3": {
        "type": "choice",
        "choice": "asked_refund",
        "probabilities": {"asked_refund": 0.9, "other": 0.1},
        "confidence": 0.9,
    },
}
CORPO = {
    "id": "gen-dec-1",
    "model": "typesafe/jev-1.13-20260917",
    "answers": RESPOSTAS,
    "usage": {"input_tokens": 1000, "cost": 0.000042},
}


def perguntar(corpo, **opcoes):
    pedidos = []

    def responder(pedido):
        pedidos.append(pedido)
        return httpx.Response(200, json=corpo)

    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        leitura = jev.decidir("conversa", PERGUNTAS, chave="chave", cliente=cliente, **opcoes)
    return leitura, pedidos


def test_pergunta_com_zdr_e_mapeia_as_respostas():
    leitura, [pedido] = perguntar(CORPO, sessao="conv-" + "1" * 300)

    enviado = json.loads(pedido.content)
    assert str(pedido.url) == "https://openrouter.ai/api/alpha/decisions"
    assert enviado["provider"] == {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
    assert (enviado["model"], enviado["state"]) == ("typesafe/jev-1.13", "conversa")
    assert len(enviado["session_id"]) == 256
    assert enviado["questions"]["B1"] == {
        "type": "noul",
        "instructions": "Offer?",
        "criteria": {"true": "yes", "false": "no"},
    }
    assert leitura.marcas["B1"].resposta == "nao"
    assert leitura.marcas["A3"].resposta == "asked_refund"
    assert leitura.modelo.endswith("20260917")
    assert (leitura.custo_usd, leitura.tokens_entrada) == (0.000042, 1000)
    assert leitura.ausentes == []


def test_o_que_nao_veio_fica_desconhecido():
    leitura, _ = perguntar({"answers": RESPOSTAS})

    assert (leitura.custo_usd, leitura.tokens_entrada) == (None, None)
    assert (leitura.modelo, leitura.id) == (None, None)


def test_resposta_ausente_e_resposta_invalida_ficam_separadas():
    leitura, _ = perguntar(CORPO | {"answers": {"B1": {"noul": 1.5}}})

    assert (leitura.ausentes, leitura.invalidas) == (["A3"], ["B1"])
    assert leitura.marcas["A3"].resposta is None


@pytest.mark.parametrize("corpo", [{"answers": ["x"]}, {"usage": {"cost": "x"}}, {"usage": "x"}])
def test_formato_inesperado_vira_erro_do_modelo(corpo):
    with pytest.raises(ErroFormato):
        perguntar(corpo)
