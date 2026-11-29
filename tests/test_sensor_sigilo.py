import logging
import traceback
from pathlib import Path

import httpx
import pytest

from athena.ia import openrouter
from athena.sensor import jev
from athena.sensor.estado import Msg, montar
from athena.sensor.marcas import PerguntaJev

PACOTE = Path(__file__).resolve().parent.parent / "athena"
TEXTO = "frase-inventada-do-cliente"
CHAVE = "chave-inventada"
PERGUNTAS = {"C1": PerguntaJev("noul", "x", {"true": "y", "false": "n"})}


@pytest.mark.parametrize(
    ("marca", "dono"),
    [
        ("openrouter.ai", "ia/openrouter.py"),
        ("alpha/decisions", "sensor/jev.py"),
        ("typesafe/jev", "sensor/jev.py"),
    ],
)
def test_so_um_modulo_fala_com_o_openrouter_e_so_um_com_o_jev(marca, dono):
    achados = [
        arquivo.relative_to(PACOTE).as_posix()
        for arquivo in PACOTE.rglob("*.py")
        if marca in arquivo.read_text(encoding="utf-8")
    ]

    assert achados == [dono]


@pytest.mark.parametrize(
    "resposta",
    [
        httpx.Response(200, json={"answers": {"C1": {"noul": TEXTO}}}),
        httpx.Response(200, json={"error": {"message": TEXTO}}),
        httpx.Response(200, json={"usage": {"cost": TEXTO}}),
        httpx.Response(200, text=f"<html>{TEXTO}"),
        *[httpx.Response(status, text=TEXTO) for status in (400, 402, 404, 429, 500)],
        httpx.Response(400, text=f"max_tokens_exceeded {TEXTO}"),
        httpx.Response(404, text=f"no endpoints found {TEXTO}"),
        httpx.ConnectTimeout(TEXTO),
    ],
)
def test_texto_do_cliente_e_chave_nao_aparecem_em_log_nem_em_erro(resposta, caplog, monkeypatch):
    def responder(pedido):
        assert TEXTO in pedido.content.decode()
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    monkeypatch.setattr(openrouter.time, "sleep", lambda _: None)
    estado = montar([Msg("cliente", "t", TEXTO)], 0, "email")
    saida = ""
    with (
        caplog.at_level(logging.DEBUG),
        httpx.Client(transport=httpx.MockTransport(responder)) as cliente,
    ):
        try:
            saida = repr(jev.decidir(estado, PERGUNTAS, chave=CHAVE, cliente=cliente))
        except openrouter.ErroModelo as falha:
            saida = repr(falha) + "".join(traceback.format_exception(falha))

    assert saida
    for segredo in (TEXTO, CHAVE):
        assert segredo not in saida
        assert segredo not in caplog.text
