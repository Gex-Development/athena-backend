import json
import logging

import httpx
import pytest

from athena.ia.estruturado import ErroSemResposta
from athena.ia.openrouter import ErroModelo, ErroSemSaldo
from athena.identificacao.extracao import MAX_CONVERSA, extrair, transcrever
from athena.sensor.estado import Msg

EMAIL = "cliente-inventado@example.com"
MENSAGENS = [
    Msg("cliente", "t1", f"My order #adkz2xxw-b001 is late, e-mail {EMAIL}"),
    Msg("agente", "t2", "Thanks, I see order A2KZ8KVJ-L002."),
]


def rodar(**achados):
    conteudo = {"order_ids": [], "emails": [], "phones": []} | achados
    pedidos = []

    def responder(pedido):
        pedidos.append(json.loads(pedido.content))
        corpo = {"choices": [{"message": {"content": json.dumps(conteudo)}}]}
        return httpx.Response(200, json=corpo)

    with httpx.Client(transport=httpx.MockTransport(responder)) as cliente:
        return extrair(MENSAGENS, chave="k", cliente=cliente), pedidos[0]


def test_normaliza_e_tira_repetidos():
    candidatos, _ = rodar(
        order_ids=["#adkz2xxw-b001", "A2KZ8KVJ-L002", "ADKZ2XXW", " #123456 ", "#"],
        emails=[" Ana.Teste@Exemplo.com ", "Ana <ana.teste@exemplo.com>", "nao-e-email"],
        phones=["+1 (555) 123-4567", "555-123-4567", "0000000000", "12"],
    )

    assert candidatos.pedidos == ["ADKZ2XXW", "A2KZ8KVJ", "123456"]
    assert candidatos.emails == ["ana.teste@exemplo.com", EMAIL]
    assert candidatos.telefones == ["5551234567"]


def test_le_a_conversa_inteira_com_zdr_e_junta_o_codigo_que_o_modelo_nao_devolve():
    achados, pedido = rodar()

    assert achados.pedidos == ["ADKZ2XXW", "A2KZ8KVJ"]
    texto = pedido["messages"][1]["content"]
    assert "[CUSTOMER] My order" in texto
    assert "[AGENT] Thanks" in texto
    assert pedido["provider"]["zdr"] is True
    assert pedido["model"].startswith("anthropic/")


def falhar(mensagens, status, **corpo):
    transporte = httpx.MockTransport(lambda _: httpx.Response(status, json=corpo))
    with httpx.Client(transport=transporte) as cliente:
        return extrair(mensagens, chave="k", cliente=cliente)


def test_falha_do_modelo_nao_perde_o_que_esta_no_texto():
    achados = falhar([*MENSAGENS, Msg("cliente", "t", "fone 555-123-4567")], 200, usage={"cost": 1})

    assert (achados.pedidos, achados.uso.custo_usd) == (["ADKZ2XXW", "A2KZ8KVJ"], 3)
    assert (achados.emails, achados.telefones) == ([EMAIL], ["5551234567"])
    assert (type(achados.falha), rodar()[0].falha) == (ErroSemResposta, None)
    assert "falha" not in repr(achados)
    with pytest.raises(ErroModelo):
        falhar([Msg("cliente", "t", "quero ajuda")], 400)
    with pytest.raises(ErroSemSaldo):
        falhar(MENSAGENS, 402)


def test_conversa_enorme_mantem_o_comeco_e_o_fim():
    meio = [Msg("cliente", "t", "x" * 3000) for _ in range(30)]

    texto = transcrever([Msg("cliente", "t", "PRIMEIRA"), *meio, Msg("agente", "t", "ULTIMA")])

    assert len(texto) < MAX_CONVERSA + 20
    assert texto.startswith("[CUSTOMER] PRIMEIRA")
    assert texto.endswith("[AGENT] ULTIMA")


def test_nada_do_cliente_aparece_em_log_nem_no_repr(caplog):
    with caplog.at_level(logging.DEBUG):
        candidatos, _ = rodar(emails=[EMAIL], phones=["5551234567"], order_ids=["ADKZ2XXW"])

    for dado in (EMAIL, "5551234567", "ADKZ2XXW"):
        assert dado not in repr(candidatos)
        assert dado not in caplog.text
