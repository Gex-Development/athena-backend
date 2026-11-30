import json
import traceback

import httpx
import pytest
from pydantic import BaseModel, ConfigDict

from athena.ia.estruturado import ErroSemResposta, perguntar
from athena.ia.openrouter import ErroEstadoGrande, ErroModelo, ErroSemSaldo, ErroZDR

TEXTO = "frase-inventada-do-cliente"


class Resposta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nomes: list[str]


def resposta(conteudo, **mudancas):
    corpo = {
        "model": "modelo-usado",
        "choices": [{"message": {"content": conteudo}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0001},
    }
    return httpx.Response(200, json=corpo | mudancas)


def chamar(*respostas, modelos=("a", "a", "b")):
    fila, pedidos = list(respostas), []

    def responder(pedido):
        pedidos.append(json.loads(pedido.content))
        return fila.pop(0)

    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        try:
            saida = perguntar(
                "sistema", TEXTO, Resposta, modelos=modelos, chave="k", cliente=cliente
            )
        except ErroModelo as falha:
            saida = falha
    return saida, pedidos


BOA = '{"nomes": ["x"]}'


def test_pede_saida_estruturada_com_zdr():
    (saida, uso), [pedido] = chamar(resposta(BOA))

    assert saida.nomes == ["x"]
    assert (uso.modelo, uso.custo_usd, uso.tokens_entrada, uso.tokens_saida) == (
        "modelo-usado",
        0.0001,
        100,
        20,
    )
    assert pedido["provider"] == {
        "require_parameters": True,
        "zdr": True,
        "data_collection": "deny",
        "allow_fallbacks": False,
    }
    formato = pedido["response_format"]["json_schema"]
    assert formato["strict"] is True
    assert formato["schema"]["required"] == ["nomes"]
    assert formato["schema"]["additionalProperties"] is False
    assert pedido["temperature"] == 0


def test_o_que_nao_veio_fica_desconhecido_mesmo_com_tentativa_antes():
    sem_custo = resposta(TEXTO, usage={})

    (_, uso), _ = chamar(sem_custo, resposta(BOA, usage={"cost": 1}, model=None))

    assert (uso.custo_usd, uso.modelo, uso.tokens_entrada) == (None, None, None)


def test_aceita_json_dentro_de_cerca_de_codigo():
    (saida, _), _ = chamar(resposta(f"```json\n{BOA}\n```"))

    assert saida.nomes == ["x"]


def test_fora_do_formato_repete_e_depois_vai_para_o_reserva():
    ruim = resposta(TEXTO)

    (saida, uso), pedidos = chamar(ruim, resposta('{"nomes": 1}'), resposta(BOA))

    assert saida.nomes == ["x"]
    assert uso.custo_usd == pytest.approx(0.0003)
    assert [p["model"] for p in pedidos] == ["a", "a", "b"]


@pytest.mark.parametrize(
    "ruim",
    [
        resposta(TEXTO),
        resposta(None),
        resposta(f'{{"nomes": ["{TEXTO}"], "outro": 1}}'),
        resposta(BOA, choices=[]),
    ],
)
def test_se_todos_falham_o_erro_nao_mostra_o_texto(ruim):
    falha, pedidos = chamar(ruim, ruim, ruim)

    assert isinstance(falha, ErroSemResposta)
    assert falha.custo_usd == pytest.approx(0.0003)
    assert len(pedidos) == 3
    assert TEXTO not in "".join(traceback.format_exception(falha))


def test_resposta_cortada_tem_erro_proprio_e_nao_repete():
    cortada = resposta(BOA, choices=[{"message": {"content": "{"}, "finish_reason": "length"}])

    falha, pedidos = chamar(cortada)

    assert "cortada" in str(falha)
    assert (falha.custo_usd, len(pedidos)) == (0.0001, 1)


@pytest.mark.parametrize("uso", [TEXTO, {"cost": TEXTO, "prompt_tokens": TEXTO}, None])
def test_uso_estranho_nao_descarta_resposta_boa(uso):
    (saida, lido), _ = chamar(resposta(BOA, usage=uso))

    assert (saida.nomes, lido.custo_usd, lido.tokens_entrada) == (["x"], None, None)


@pytest.mark.parametrize(
    ("ruim", "tipo"),
    [
        (httpx.Response(400, text=TEXTO), ErroModelo),
        (httpx.Response(402, text=TEXTO), ErroSemSaldo),
        (httpx.Response(404, text=f"data policy {TEXTO}"), ErroZDR),
        (httpx.Response(400, text=f"max_tokens_exceeded {TEXTO}"), ErroEstadoGrande),
    ],
)
def test_erro_de_http_nao_vai_para_o_reserva(ruim, tipo):
    falha, pedidos = chamar(ruim)

    assert (type(falha), len(pedidos)) == (tipo, 1)


def test_sem_modelo_configurado_da_erro():
    falha, pedidos = chamar(modelos=())

    assert (type(falha), pedidos) == (ErroSemResposta, [])


@pytest.mark.parametrize("uso", [{"cost": 0.0001}, {}])
def test_reserva_que_falha_nao_perde_o_custo_de_quem_ja_respondeu(uso):
    falha, pedidos = chamar(resposta(TEXTO, usage=uso), httpx.Response(402, text=TEXTO))

    assert (type(falha), len(pedidos)) == (ErroSemSaldo, 2)
    assert falha.custo_usd == uso.get("cost")


def test_primeira_chamada_que_falha_nao_informa_custo():
    falha, _ = chamar(httpx.Response(402, text=TEXTO))

    assert not hasattr(falha, "custo_usd")
