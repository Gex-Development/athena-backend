import hashlib
import hmac
import json
import logging

import pytest

from athena.api.entrada import aceitar, aceitar_troca_de_time, assinatura_valida, instante_valido

SEGREDO = "segredo-inventado"
TEXTO = "quero cancelar, meu e-mail é ana@exemplo.com"
CAIXAS = frozenset({62})


def assinar(corpo: bytes, instante: str, segredo: str = SEGREDO) -> str:
    conteudo = instante.encode() + b"." + corpo
    return "sha256=" + hmac.new(segredo.encode(), conteudo, hashlib.sha256).hexdigest()


def carga(**mudancas) -> dict:
    return {
        "event": "message_created",
        "id": 900,
        "content": TEXTO,
        "message_type": "incoming",
        "private": False,
        "account": {"id": 1, "name": "GEX"},
        "inbox": {"id": 62, "name": "Teste"},
        "conversation": {"id": 77, "inbox_id": 62, "status": "open"},
        "sender": {"id": 12, "name": "Ana", "email": "ana@exemplo.com"},
    } | mudancas


def troca_de_time(**mudancas) -> dict:
    return {
        "event": "conversation_updated",
        "id": 77,
        "inbox_id": 62,
        "account": {"id": 1},
        "meta": {"team": {"id": 2, "name": "Retencao"}},
        "changed_attributes": [
            {"updated_at": {"previous_value": "ontem", "current_value": "hoje"}},
            {"team_id": {"previous_value": 1, "current_value": 2}},
        ],
    } | mudancas


def ler(dados, conta=1, caixas=CAIXAS):
    return aceitar(json.dumps(dados).encode(), conta, caixas)


def test_assinatura_do_corpo_cru_confere():
    corpo = '{"content": "olá"}'.encode()

    assert assinatura_valida(SEGREDO, assinar(corpo, "1000"), "1000", corpo)


@pytest.mark.parametrize(
    ("segredo", "assinatura", "instante", "corpo"),
    [
        (SEGREDO, assinar(b"{}", "1000"), "1000", b"{ }"),
        (SEGREDO, assinar(b"{}", "1000"), "1001", b"{}"),
        (SEGREDO, assinar(b"{}", "1000", "outro"), "1000", b"{}"),
        (SEGREDO, assinar(b"{}", "1000").removeprefix("sha256="), "1000", b"{}"),
        (SEGREDO, "", "1000", b"{}"),
        (SEGREDO, "sha256=é", "1000", b"{}"),
    ],
)
def test_assinatura_errada_e_recusada(segredo, assinatura, instante, corpo):
    assert not assinatura_valida(segredo, assinatura, instante, corpo)


@pytest.mark.parametrize("instante", ["700", "1000", "1300"])
def test_instante_dentro_de_cinco_minutos_passa(instante):
    assert instante_valido(instante, 1000.0)


@pytest.mark.parametrize("instante", ["699", "1301", "", "-1000", "1e3", "1000 ", "١000", "9" * 13])
def test_instante_vencido_ou_malformado_e_recusado(instante):
    assert not instante_valido(instante, 1000.0)


@pytest.mark.parametrize(
    "remetente", [{"id": 12}, {"id": 12, "type": "contact"}, {"id": 12, "type": None}]
)
def test_mensagem_do_cliente_na_caixa_atendida_passa_sem_o_texto(remetente):
    mensagem = ler(carga(sender=remetente))

    assert (mensagem.id, mensagem.conversation.id, mensagem.inbox.id) == (900, 77, 62)
    assert TEXTO not in repr(mensagem)
    assert not hasattr(mensagem, "content")


@pytest.mark.parametrize(
    "mudanca",
    [
        {"event": "message_updated"},
        {"event": "conversation_created"},
        {"message_type": "outgoing"},
        {"message_type": "template"},
        {"message_type": 1},
        {"private": True},
        {"private": None},
        {"private": 0},
        {"private": 0.0},
        {"private": "false"},
        {"sender": {}},
        {"sender": {"id": "12"}},
        {"sender": {"id": 1, "type": ""}},
        {"sender": [{"id": 12}]},
        {"sender": {"id": 1, "type": "user"}},
        {"sender": {"id": 1, "type": "agent_bot"}},
        {"sender": None},
        {"account": {"id": 2}},
        {"account": {"id": True}},
        {"inbox": {"id": 63}},
        {"inbox": {"id": 63}, "conversation": {"id": 77, "inbox_id": 63}},
        {"conversation": {"id": 77, "inbox_id": 63}},
        {"conversation": {"id": 77}},
        {"conversation": {"id": 0, "inbox_id": 62}},
        {"id": 2**63},
        {"id": -1},
        {"id": None},
        {"id": True},
        {"id": 900.0},
        {"id": "900"},
    ],
)
def test_o_que_nao_e_fala_do_cliente_na_caixa_atendida_fica_de_fora(mudanca):
    assert ler(carga(**mudanca)) is None


def test_lista_vazia_ou_conta_ausente_nao_aceita_nada():
    assert ler(carga(), caixas=frozenset()) is None
    assert ler(carga(), conta=None) is None


@pytest.mark.parametrize("corpo", [b"", b"[]", b"null", b"{", b"\xff", b"[" * 5000])
def test_corpo_que_nao_e_o_esperado_nao_quebra(corpo):
    assert aceitar(corpo, 1, CAIXAS) is None


def test_o_maior_id_aceito_cabe_no_banco():
    assert ler(carga(id=2**63 - 1)).id == 2**63 - 1


@pytest.mark.parametrize(
    ("corpo", "campos"),
    [
        (b"{", "corpo"),
        (json.dumps(carga(id="900", sender={"email": TEXTO})).encode(), "id, sender.id"),
        (json.dumps(carga(conversation={TEXTO: 7, "id": 5})).encode(), "conversation.inbox_id"),
    ],
)
def test_entrega_fora_do_formato_avisa_so_com_o_nome_do_campo(caplog, corpo, campos):
    aceitar(corpo, 1, CAIXAS)

    assert caplog.messages == [f"Entrega do Chatwoot fora do formato: {campos}"]


@pytest.mark.parametrize(
    "mudanca",
    [
        {"event": "conversation_created", "sender": None},
        {"message_type": "outgoing", "sender": {"id": 1, "type": "user"}},
        {"private": True},
        {"account": {"id": 2}},
    ],
)
def test_o_que_fica_de_fora_de_proposito_nao_avisa(caplog, mudanca):
    with caplog.at_level(logging.DEBUG):
        assert ler(carga(**mudanca)) is None

    assert caplog.messages == []


@pytest.mark.parametrize("mudanca", [{}, {"account": None}])
def test_troca_de_time_na_caixa_atendida_e_aceita(mudanca):
    conversa = aceitar_troca_de_time(json.dumps(troca_de_time(**mudanca)).encode(), 1, CAIXAS)

    assert (conversa.id, conversa.inbox_id, conversa.time_novo) == (77, 62, 2)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"changed_attributes": [{"team_id": {"previous_value": 1, "current_value": None}}]},
        {"changed_attributes": [{"team_id": {"previous_value": 2, "current_value": 2}}]},
        {"changed_attributes": [{"status": {"previous_value": 0, "current_value": 1}}]},
        {"changed_attributes": None},
        {"inbox_id": 63},
        {"account": {"id": 2}},
        {"event": "conversation_created"},
    ],
)
def test_conversa_alterada_sem_time_novo_ou_de_fora_e_ignorada(caplog, mudanca):
    corpo = json.dumps(troca_de_time(**mudanca)).encode()

    assert aceitar_troca_de_time(corpo, 1, CAIXAS) is None
    assert caplog.messages == []
