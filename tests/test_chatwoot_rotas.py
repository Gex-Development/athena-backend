import pytest

from athena.ferramentas.chatwoot import rotas
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota, achar_rota

LER = Rota("GET", "/conversations/{conversa_id}")
NOTA = Rota("POST", "/conversations/{Id2}/messages", frozenset({"content"}), {"private": True})
ROTAS = (LER, NOTA, Rota("GET", "/a.b"))


def recusada(metodo, caminho, corpo=None):
    with pytest.raises(FalhaChatwoot) as falha:
        achar_rota(ROTAS, metodo, caminho, corpo)
    return (falha.value.codigo, str(falha.value)) == ("rota_recusada", "Chatwoot: rota_recusada")


def test_acha_a_rota_pelo_metodo_e_pelo_caminho_inteiro():
    corpo = {"content": "x", "private": True}
    assert achar_rota(ROTAS, "GET", "/conversations/1234567890", None) is LER
    assert achar_rota(ROTAS, "POST", "/conversations/7/messages", corpo) is NOTA


@pytest.mark.parametrize(
    ("metodo", "caminho"),
    [
        ("POST", "/conversations/702"),
        ("PATCH", "/conversations/702"),
        ("GET", "/conversations/702/toggle_status"),
        ("GET", "/conversations/702\n"),
        ("GET", "/conversations/702?x=1"),
        ("GET", "/conversations/../contacts/1"),
        ("GET", "/conversations/0"),
        ("GET", "/conversations/٧"),
        ("GET", "/conversations/"),
        ("GET", "/contacts/1"),
        ("GET", "/axb"),
        ("get", "/conversations/702"),
        ("GET", "/conversations/12345678901"),
    ],
)
def test_fora_da_lista_e_recusada(metodo, caminho):
    assert recusada(metodo, caminho)


@pytest.mark.parametrize(
    "corpo",
    [
        None,
        {"content": "x"},
        {"content": "x", "private": False},
        {"content": "x", "private": 1},
        {"content": "x", "private": True, "attachments": []},
        {},
        ["content", "private"],
    ],
)
def test_corpo_diferente_do_declarado_e_recusado(corpo):
    assert recusada("POST", "/conversations/7/messages", corpo)


def test_leitura_nao_aceita_corpo():
    for corpo in ({}, [], {"status": "resolved"}):
        assert recusada("GET", "/conversations/702", corpo)


def test_valor_fixo_entra_no_corpo_exigido_e_nao_muda_depois():
    fixos = {"private": True}
    rota = Rota("POST", "/a", frozenset(), fixos)
    fixos["private"] = False

    assert [rota.aceita({"private": valor}) for valor in (True, False)] == [True, False]
    with pytest.raises(TypeError):
        rota.fixos["private"] = False


def test_valor_fixo_que_nao_e_simples_e_recusado():
    for valor in ([True], {"p": True}, 1.5):
        with pytest.raises(ValueError, match="valor fixo"):
            Rota("POST", "/a", fixos={"x": valor})


CODIGOS = {
    "nao_autorizado": (401, 403),
    "nao_encontrado": (404,),
    "limite": (429,),
    "tempo": (408,),
    "indisponivel": (500, 503, 599),
    "resposta_invalida": (199, 301, 400, 422, 600),
}


@pytest.mark.parametrize("codigo", CODIGOS)
def test_status_vira_codigo(codigo):
    for status in CODIGOS[codigo]:
        falha = rotas.falha_do_status(status)
        assert (falha.codigo, falha.status) == (codigo, status)
        assert str(falha) == f"Chatwoot: {codigo} (HTTP {status})"


def test_sucesso_nao_e_falha():
    assert [rotas.falha_do_status(status) for status in (200, 204, 299)] == [None] * 3


def test_prazo_desce_e_nunca_fica_negativo(monkeypatch):
    relogio = iter([100.0, 108.0, 200.0])
    monkeypatch.setattr(rotas.time, "monotonic", lambda: next(relogio))
    prazo = Prazo()

    assert (prazo.restante(), prazo.restante()) == (12.0, 0.0)


def test_prazo_sem_fim_e_recusado():
    for segundos in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(ValueError, match="finito"):
            Prazo(segundos)
