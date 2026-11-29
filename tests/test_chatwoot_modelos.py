import traceback
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from athena.ferramentas.chatwoot.modelos import Conversa, ler
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot
from tests.chatwoot_falso import CLIENTE, conversa

NAO_INTEIROS = (None, True, "62", 62.0, 0, -1)
NAO_DATAS = (True, "1790000000", "2026-09-21", 1.5, 0, -1, 10**10, 10**30)
ERRADAS = [
    *(None, [], "x", {"id": CLIENTE}),
    *(conversa(702, **{c: v}) for c in ("id", "account_id", "inbox_id") for v in NAO_INTEIROS),
    *(conversa(702, **{c: v}) for c in ("created_at", "last_activity_at") for v in NAO_DATAS),
    *(conversa(702, meta={"sender": contato}) for contato in (CLIENTE, {"email": CLIENTE})),
    *(conversa(702, meta={"sender": {"id": valor}}) for valor in NAO_INTEIROS),
    *(
        conversa(702, meta={"sender": {"id": 5, campo: [CLIENTE]}})
        for campo in ("name", "email", "phone_number")
    ),
    conversa(702, status=7),
    conversa(702, meta={"channel": 7}),
]


def test_conversa_guarda_so_os_campos_usados_e_esconde_o_contato():
    crua = conversa(702, custom_attributes={"segredo": "x"})
    crua["meta"]["sender"]["additional_attributes"] = {"segredo": "x"}
    lida = ler(Conversa, crua)

    assert (lida.numero, lida.conta, lida.caixa, lida.canal) == (702, 1, 62, "Channel::Api")
    assert (lida.criada_em, lida.criada_em.tzinfo) == (
        datetime(2026, 9, 21, 14, 13, 20, tzinfo=UTC),
        UTC,
    )
    assert (lida.status, lida.ultima_atividade.timestamp()) == ("open", 1_790_000_702)
    assert (lida.contato.email, lida.contato.telefone) == (CLIENTE, "+5511999998888")
    assert (lida.contato.id, lida.contato.nome) == (5, "Ana Inventada")
    assert "segredo" not in lida.model_dump_json()
    vistos = repr(lida) + repr(lida.contato)
    assert not [dado for dado in (CLIENTE, "Ana", "+55") if dado in vistos]


def test_ultima_atividade_usa_a_reserva_so_quando_o_campo_falta():
    crua = conversa(702, timestamp=1_790_000_099)
    assert ler(Conversa, crua).ultima_atividade.timestamp() == 1_790_000_702
    assert ler(Conversa, crua | {"last_activity_at": None}).ultima_atividade is None

    del crua["last_activity_at"]
    assert ler(Conversa, crua).ultima_atividade.timestamp() == 1_790_000_099


@pytest.mark.parametrize("meta", [None, {}, [], "x", {"sender": None, "channel": None}])
def test_campo_opcional_pode_faltar(meta):
    lida = ler(Conversa, {"id": 702, "account_id": 1, "inbox_id": 62, "meta": meta})

    assert (lida.status, lida.contato, lida.canal) == (None, None, None)
    assert (lida.criada_em, lida.ultima_atividade) == (None, None)


@pytest.mark.parametrize("dados", ERRADAS)
def test_objeto_fora_do_formato_nao_mostra_o_conteudo(dados):
    with pytest.raises(FalhaChatwoot, match="resposta_invalida") as falha:
        ler(Conversa, dados)
    assert CLIENTE not in "".join(traceback.format_exception(falha.value))
    assert falha.value.__context__ is None


def test_erro_do_proprio_modelo_tambem_esconde_o_conteudo():
    with pytest.raises(ValidationError) as erro:
        Conversa.model_validate({"id": CLIENTE})
    assert CLIENTE not in str(erro.value)
