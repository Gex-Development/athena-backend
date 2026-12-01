from urllib.parse import parse_qsl

import httpx
import pytest

from athena.config.cifra import SegredoCifrado, decifrar
from athena.config.settings import Settings
from athena.planilhas import google as modulo
from athena.planilhas.acesso import CHAVE, ESCOPO, ESCOPOS, conectar, token_de_acesso
from athena.planilhas.google import TOKEN, ErroGoogle, pedir
from tests.configuracao_falsa import EngineFalsa
from tests.planilhas_falsas import CAMPOS, CHAVE_AES, Google

TOKENS = {"access_token": "acesso", "refresh_token": "renova", "scope": f"openid {ESCOPO}"}
CLIENTE = {"client_id": "cliente-inventado", "client_secret": "segredo-inventado"}
SETTINGS = Settings(database_url="postgresql://u:s@h/db", **CAMPOS)


@pytest.fixture
def google():
    return Google()


def ligar(google, engine):
    conectar(SETTINGS, engine, google.http, "codigo", "https://a/volta", "chefe@gexcorp.com.br")


def enviado(google):
    return dict(parse_qsl(google.pedidos[-1].content.decode()))


def test_conectar_guarda_so_o_refresh_token_cifrado(google):
    google.token, engine = (200, TOKENS), EngineFalsa()

    ligar(google, engine)

    assert enviado(google) == CLIENTE | {
        "grant_type": "authorization_code",
        "code": "codigo",
        "redirect_uri": "https://a/volta",
    }
    assert "renova" not in str(engine.valores)
    guardado = SegredoCifrado.model_validate(engine.valores[CHAVE])
    assert decifrar(CHAVE_AES, CHAVE, guardado) == "renova"


@pytest.mark.parametrize(
    ("resposta", "motivo"),
    [
        ((400, {"error": "invalid_grant"}), "invalid_grant"),
        ((200, TOKENS | {"refresh_token": None}), "sem_token"),
        ((200, TOKENS | {"scope": "openid"}), "escopo"),
        ((200, TOKENS | {"scope": ESCOPOS[0]}), "escopo"),
        ((200, TOKENS | {"scope": ESCOPOS[1]}), "escopo"),
    ],
)
def test_conectar_que_falha_mantem_a_autorizacao_anterior(google, resposta, motivo):
    google.token, engine = resposta, EngineFalsa()
    engine.valores[CHAVE] = "anterior"

    with pytest.raises(ErroGoogle) as falha:
        ligar(google, engine)

    assert falha.value.motivo == motivo
    assert "não respondeu" not in falha.value.mensagem
    assert engine.valores == {CHAVE: "anterior"}


def test_escopo_ausente_vale_o_pedido_e_token_ausente_vira_falha(google):
    google.token, engine = (200, {"refresh_token": "renova"}), EngineFalsa()

    ligar(google, engine)

    with pytest.raises(ErroGoogle, match="bad_response"):
        token_de_acesso(SETTINGS, engine, google.http)


def test_token_de_acesso_usa_o_refresh_token_guardado(google):
    google.token, engine = (200, TOKENS), EngineFalsa()
    ligar(google, engine)

    assert token_de_acesso(SETTINGS, engine, google.http) == "acesso"
    esperado = {"grant_type": "refresh_token", "refresh_token": "renova"}
    assert enviado(google) == CLIENTE | esperado


@pytest.mark.parametrize(
    ("valores", "motivo"),
    [
        ({}, "desconectada"),
        ({CHAVE: "lixo"}, "ilegivel"),
        ({CHAVE: {"nonce": "AAAA", "dados": "AAAA"}}, "ilegivel"),
    ],
)
def test_sem_autorizacao_que_abra_nao_fala_com_o_google(google, valores, motivo):
    engine = EngineFalsa()
    engine.valores = valores

    with pytest.raises(ErroGoogle) as falha:
        token_de_acesso(SETTINGS, engine, google.http)

    assert (falha.value.motivo, google.pedidos) == (motivo, [])


@pytest.mark.parametrize(
    ("status", "corpo", "mensagem"),
    [
        (400, {"error": "invalid_grant"}, "O Google expirou a autorização"),
        (401, {"error": "invalid_client"}, "recusou o Client ID"),
        (401, [], "recusou a autorização"),
        (403, {"error": {"errors": [{"reason": "SERVICE_DISABLED"}]}}, "não está ativada"),
        (403, {"error": {"status": "PERMISSION_DENIED"}}, "não tem acesso"),
        (404, {"error": {"status": "NOT_FOUND"}}, "Arquivo não encontrado"),
        (403, {"error": {"details": [{}, {"reason": "RATE_LIMIT_EXCEEDED"}]}}, "limitou"),
        (429, {}, "limitou"),
        (400, {"error": {"status": "FAILED_PRECONDITION"}}, "planilha nativa"),
        (400, {"error": "<b>"}, "O Google recusou a leitura"),
        (503, {}, "instável"),
        (200, [], "fora do formato"),
    ],
)
def test_cada_falha_do_google_tem_mensagem_clara(google, status, corpo, mensagem):
    google.token = (status, corpo)

    with pytest.raises(ErroGoogle) as falha:
        pedir(google.http, "POST", TOKEN)

    assert mensagem in falha.value.mensagem
    assert "<b>" not in str(falha.value)


def test_sem_rede_e_resposta_grande_demais(google, monkeypatch):
    def cair(_):
        raise httpx.ConnectError("x")

    with pytest.raises(ErroGoogle, match="network"):
        pedir(httpx.Client(transport=httpx.MockTransport(cair)), "GET", TOKEN)
    monkeypatch.setattr(modulo, "TETO", 5)
    with pytest.raises(ErroGoogle, match="too_large"):
        pedir(google.http, "GET", TOKEN)
