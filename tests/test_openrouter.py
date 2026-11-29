import json
import logging
import traceback

import httpx
import pytest

from athena.ia import openrouter
from athena.ia.openrouter import (
    ErroEstadoGrande,
    ErroFormato,
    ErroModelo,
    ErroSemSaldo,
    ErroTempo,
    ErroZDR,
    custo_informado,
    enviar,
)

TEXTO = "frase-inventada-do-cliente"
CHAVE = "chave-inventada"


@pytest.fixture(autouse=True)
def esperas(monkeypatch):
    feitas = []
    monkeypatch.setattr(openrouter.time, "sleep", feitas.append)
    return feitas


def chamar(*respostas, corpo=None, **opcoes):
    fila, pedidos = list(respostas), []

    def responder(pedido):
        pedidos.append(pedido)
        proxima = fila.pop(0) if len(fila) > 1 else fila[0]
        if isinstance(proxima, Exception):
            raise proxima
        return proxima

    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        dados = enviar(
            "/caminho",
            corpo or {"texto": TEXTO},
            **({"chave": CHAVE, "cliente": cliente} | opcoes),
        )
    return dados, pedidos


CERTO = httpx.Response(200, json={"id": "1"})


def test_zdr_vai_em_toda_chamada_e_nao_pode_ser_desligado():
    frouxo = {"zdr": False, "allow_fallbacks": True, "require_parameters": True}

    dados, [pedido] = chamar(CERTO, corpo={"provider": frouxo})

    assert dados == {"id": "1"}
    assert str(pedido.url) == "https://openrouter.ai/api/caminho"
    assert pedido.headers["authorization"] == f"Bearer {CHAVE}"
    assert json.loads(pedido.content)["provider"] == {
        "zdr": True,
        "data_collection": "deny",
        "allow_fallbacks": False,
        "require_parameters": True,
    }


@pytest.mark.parametrize("passageira", [httpx.Response(429), httpx.ConnectTimeout("x")])
def test_falha_passageira_tenta_de_novo(passageira, esperas):
    _, pedidos = chamar(passageira, passageira, CERTO)

    assert (len(pedidos), len(esperas)) == (3, 2)


@pytest.mark.parametrize(
    ("resposta", "erro", "chamadas"),
    [
        (
            httpx.Response(404, text=f"No endpoints found matching your data policy {TEXTO}"),
            ErroZDR,
            1,
        ),
        (httpx.Response(404, text=f"No endpoints found for {TEXTO}"), ErroModelo, 1),
        (httpx.Response(402, text=TEXTO), ErroSemSaldo, 1),
        (httpx.Response(403, text=f"Key limit exceeded {TEXTO}"), ErroSemSaldo, 1),
        (httpx.Response(403, text=TEXTO), ErroModelo, 1),
        (httpx.Response(400, text=f"max_tokens_exceeded {TEXTO}"), ErroEstadoGrande, 1),
        (httpx.Response(400, text=TEXTO), ErroModelo, 1),
        (httpx.Response(500, text=TEXTO), ErroModelo, 4),
        (httpx.ReadTimeout(TEXTO), ErroModelo, 1),
        (httpx.ConnectTimeout(TEXTO), ErroModelo, 4),
        (httpx.Response(200, text=f"<html>{TEXTO}"), ErroFormato, 1),
        (httpx.Response(200, json=[TEXTO]), ErroFormato, 1),
        (httpx.Response(200, json={"error": {"message": TEXTO}}), ErroModelo, 1),
        (httpx.Response(200, json={"error": {"code": 402, "message": TEXTO}}), ErroSemSaldo, 1),
        (httpx.Response(200, json={"error": TEXTO}), ErroModelo, 1),
    ],
)
def test_erro_tem_tipo_proprio_e_nao_mostra_texto_nem_chave(
    resposta, erro, chamadas, esperas, caplog
):
    with caplog.at_level(logging.DEBUG), pytest.raises(ErroModelo) as falha:
        chamar(resposta)

    assert type(falha.value) is erro
    assert len(esperas) == chamadas - 1
    saida = "".join(traceback.format_exception(falha.value)) + caplog.text
    assert TEXTO not in saida
    assert CHAVE not in saida


@pytest.mark.parametrize(("uso", "custo"), [({}, None), ({"cost": 0}, 0), ({"cost": "0.5"}, 0.5)])
def test_custo_so_e_conhecido_quando_o_openrouter_informa(uso, custo):
    assert custo_informado(uso) == custo


@pytest.mark.parametrize(("pedida", "pausa"), [("7", 7), ("9" * 5000, 30), ("²", 2)])
def test_429_respeita_o_retry_after_com_teto(pedida, pausa, esperas):
    chamar(httpx.Response(429, headers={"retry-after": pedida.encode()}), CERTO)

    assert esperas == [pausa]


def test_resposta_boa_nao_olha_o_retry_after(monkeypatch):
    monkeypatch.delattr(openrouter, "pausa")
    boa = httpx.Response(200, json={"id": "1"}, headers={"retry-after": "²".encode()})

    assert chamar(boa)[0] == {"id": "1"}


@pytest.mark.parametrize("chave", [None, ""])
def test_sem_chave_nao_chama_o_modelo(chave):
    def responder(_):
        pytest.fail("não devia chamar o modelo")

    with (
        httpx.Client(transport=httpx.MockTransport(responder)) as cliente,
        pytest.raises(ErroModelo, match="falta a chave"),
    ):
        enviar("/caminho", {}, chave=chave, cliente=cliente)


@pytest.fixture
def relogio(monkeypatch, esperas):
    monkeypatch.setattr(openrouter.time, "monotonic", lambda: 100 + sum(esperas))


@pytest.mark.parametrize(
    ("passageira", "prazo", "pausas"),
    [
        (httpx.Response(503), 102.9, []),
        (httpx.Response(503), 103, [2]),
        (httpx.Response(429, headers={"retry-after": "7"}), 107.9, []),
        (httpx.Response(429, headers={"retry-after": "7"}), 108, [7]),
        (httpx.ConnectTimeout("x"), 103.9, []),
        (httpx.ConnectTimeout("x"), 104, [3]),
    ],
)
def test_so_repete_se_a_pausa_cabe_no_prazo(passageira, prazo, pausas, esperas, relogio):
    with pytest.raises(ErroModelo, match="HTTP 503|HTTP 429|Timeout") as falha:
        chamar(passageira, prazo=prazo)

    assert type(falha.value) is ErroModelo
    assert esperas == pausas


@pytest.mark.parametrize(("prazo", "limite"), [(None, 12), (500, 12), (105, 5), (101, 1)])
def test_espera_da_chamada_nao_passa_do_prazo(prazo, limite, relogio):
    _, [pedido] = chamar(CERTO, prazo=prazo, espera=12)

    assert set(pedido.extensions["timeout"].values()) == {limite}


@pytest.mark.parametrize("prazo", [100.9, 100, 0, float("nan")])
def test_prazo_vencido_nao_chama_o_modelo(prazo, relogio):
    with pytest.raises(ErroTempo):
        chamar(AssertionError("não devia chamar o modelo"), prazo=prazo)


@pytest.mark.parametrize("ultima", [httpx.Response(503), httpx.ConnectTimeout("x")])
def test_pausa_que_passa_do_prazo_mantem_o_ultimo_erro(ultima, relogio, esperas, monkeypatch):
    monkeypatch.setattr(openrouter.time, "sleep", lambda _: esperas.append(100))

    with pytest.raises(ErroModelo, match="HTTP 503|ConnectTimeout") as falha:
        chamar(ultima, AssertionError("não devia repetir"), prazo=110)

    assert type(falha.value) is ErroModelo
