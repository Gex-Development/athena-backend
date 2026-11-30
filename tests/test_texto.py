import json
import logging
import traceback
from types import MappingProxyType

import httpx
import pytest

from athena.ia.estruturado import ErroSemResposta, Uso
from athena.ia.openrouter import ErroFormato, ErroModelo, ErroZDR
from athena.ia.texto import completar

TEXTO = "frase-inventada-do-cliente"
CHAVE = "chave-inventada"
MENSAGENS = [MappingProxyType({"role": p, "content": TEXTO + p}) for p in ("system", "user")]
ESTRANHOS = [TEXTO, True, [1], -0.01, 1e999, float("nan"), "nan"]


def resposta(conteudo=TEXTO, **mudancas):
    corpo = {
        "model": "modelo-usado",
        "choices": [{"message": {"content": conteudo}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.01},
    }
    return httpx.Response(200, text=json.dumps(corpo | mudancas))


def chamar(*respostas, **mudancas):
    fila, pedidos = list(respostas), []

    def responder(pedido):
        pedidos.append(json.loads(pedido.content))
        return fila.pop(0)

    opcoes = {"modelo": "m", "max_tokens": 500, "temperatura": 0.4, "esforco": "minimal"}
    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        texto = completar(
            MENSAGENS, **(opcoes | mudancas), chave=CHAVE, cliente=cliente, tentativas=1
        )
    return texto, pedidos


def test_pede_texto_livre_com_zdr_e_sem_lista_de_provedores():
    texto, [pedido] = chamar(resposta(f"  {TEXTO}\n"))

    assert (texto.conteudo, texto.motivo_parada) == (TEXTO, "stop")
    assert (texto.uso.modelo, texto.uso.custo_usd) == ("modelo-usado", 0.01)
    assert pedido == {
        "model": "m",
        "messages": MENSAGENS,
        "temperature": 0.4,
        "max_tokens": 500,
        "reasoning": {"effort": "minimal"},
        "usage": {"include": True},
        "stream": False,
        "provider": {"zdr": True, "data_collection": "deny", "allow_fallbacks": False},
    }


def test_sem_esforco_o_raciocinio_vai_desligado():
    _, [pedido] = chamar(resposta(), esforco=None)

    assert pedido["reasoning"] == {"enabled": False}


@pytest.mark.parametrize("uso", [None, TEXTO, *({"cost": custo} for custo in ESTRANHOS)])
def test_resposta_vazia_e_cortada_nao_e_erro_e_custo_estranho_fica_desconhecido(uso):
    cortado = [{"message": {"content": None}, "finish_reason": "length"}]

    texto, _ = chamar(resposta(choices=cortado, usage=uso))

    assert (texto.conteudo, texto.motivo_parada, texto.uso.custo_usd) == ("", "length", None)


@pytest.mark.parametrize(
    ("ruim", "erro"),
    [
        (resposta(choices=[]), ErroSemResposta),
        (resposta(choices=[{"message": TEXTO}]), ErroSemResposta),
        *((resposta(conteudo), ErroSemResposta) for conteudo in ([TEXTO], [], {}, 0, False)),
        (resposta(choices=[{"message": {}}]), ErroSemResposta),
        (httpx.Response(200, text=TEXTO), ErroFormato),
        (httpx.Response(404, text=f"data policy {TEXTO}"), ErroZDR),
        (httpx.Response(500, text=TEXTO), ErroModelo),
    ],
)
def test_falha_tem_tipo_e_nao_mostra_o_texto(ruim, erro, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(ErroModelo) as falha:
        chamar(ruim)

    assert type(falha.value) is erro
    assert getattr(falha.value, "custo_usd", 0.01) == 0.01
    saida = "".join(traceback.format_exception(falha.value)) + caplog.text
    assert TEXTO not in saida
    assert CHAVE not in saida


@pytest.mark.parametrize("tokens", [None, TEXTO, True, -1, 1.5, float("nan")])
def test_campo_de_outro_tipo_fica_desconhecido_e_o_texto_vale(tokens):
    escolha = {"message": {"content": "oi"}, "finish_reason": [TEXTO]}
    uso = {"cost": 0.01, "prompt_tokens": tokens, "completion_tokens": tokens}

    texto, _ = chamar(resposta(choices=[escolha], model={"nome": TEXTO}, usage=uso))

    assert (texto.conteudo, texto.motivo_parada) == ("oi", None)
    assert texto.uso == Uso(None, 0.01, None, None)


def test_repr_nao_mostra_o_texto():
    texto, _ = chamar(resposta())

    assert TEXTO not in repr(texto)
