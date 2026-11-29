import traceback
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from athena.ferramentas.chatwoot.modelos import Conversa, Mensagem, ler, ler_lista
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot
from tests.chatwoot_falso import CLIENTE, conversa, mensagem

NAO_INTEIROS = (None, True, "62", 62.0, 0, -1)
ENDERECOS_TORTOS = (None, 7, "", "http://[x", "SEGREDO", "data:image/png;base64,SEGREDO")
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


def test_mensagem_guarda_so_os_campos_usados_e_esconde_texto_e_anexo():
    anexo = {"file_type": "image", "data_url": "https://c.exemplo.com/abc/foto%201%2Fb.png?k=v"}
    crua = mensagem(1, content=CLIENTE, attachments=[anexo], content_attributes={"abc": 1})
    crua["sender"]["email"] = "abc@exemplo.com"
    crua |= {"message_type": 1, "private": True}
    lida = ler(Mensagem, crua)

    assert (lida.id, lida.conversa, lida.caixa, lida.tipo, lida.privada) == (1, 702, 62, 1, True)
    assert (lida.texto, lida.autor) == (CLIENTE, "contact")
    assert lida.criada_em == datetime(2026, 9, 21, 14, 13, 21, tzinfo=UTC)
    assert [(a.tipo, a.nome) for a in lida.anexos] == [("image", "foto 1/b.png")]
    assert "abc" not in lida.model_dump_json()
    assert not [dado for dado in (CLIENTE, "foto") if dado in repr(lida)]


def test_mensagem_sem_texto_autor_e_anexo():
    lida = ler(Mensagem, mensagem(1, content=None, sender=None, attachments=None))

    assert (lida.texto, lida.autor, lida.anexos) == (None, None, ())


@pytest.mark.parametrize("tipo", ["fallback", "share", "location", "contact", None])
def test_endereco_de_fora_nao_vira_nome_de_anexo(tipo):
    anexo = {"file_type": tipo, "data_url": "https://loja.exemplo.com/redefinir/SEGREDO?x=1"}
    [lido] = ler(Mensagem, mensagem(1, attachments=[anexo])).anexos

    assert (lido.tipo, lido.nome) == (tipo, None)


@pytest.mark.parametrize(
    ("anexo", "tipo"),
    [
        (None, None),
        ({"file_type": ["file"], "data_url": "https://x/y"}, None),
        *(({"file_type": "file", "data_url": url}, "file") for url in ENDERECOS_TORTOS),
    ],
)
def test_anexo_torto_continua_contado_sem_nome(anexo, tipo):
    [lido] = ler(Mensagem, mensagem(1, attachments=[anexo])).anexos

    assert (lido.tipo, lido.nome) == (tipo, None)


@pytest.mark.parametrize(
    "campos",
    [
        *({c: v} for c in ("id", "conversation_id", "inbox_id") for v in NAO_INTEIROS),
        *({"created_at": valor} for valor in (None, *NAO_DATAS)),
        *({"message_type": valor} for valor in (None, True, "0", 0.0, -1)),
        *({"private": valor} for valor in (None, 0, "false")),
        *({"attachments": valor} for valor in (CLIENTE, {}, 7)),
        {"content": [CLIENTE]},
        {"sender": {"type": 7}},
    ],
)
def test_mensagem_fora_do_formato_derruba_a_lista_sem_mostrar_o_conteudo(campos):
    with pytest.raises(FalhaChatwoot, match="resposta_invalida") as falha:
        ler_lista(Mensagem, {"payload": [mensagem(1), mensagem(2, content=CLIENTE) | campos]})
    assert CLIENTE not in "".join(traceback.format_exception(falha.value))


@pytest.mark.parametrize("campo", ["conversation_id", "message_type", "private", "created_at"])
def test_campo_obrigatorio_da_mensagem_nao_pode_faltar(campo):
    crua = mensagem(1)
    del crua[campo]
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        ler(Mensagem, crua)


@pytest.mark.parametrize("dados", [None, [], "x", {}, {"payload": None}, {"payload": {}}])
def test_lista_fora_do_formato_falha(dados):
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        ler_lista(Mensagem, dados)
