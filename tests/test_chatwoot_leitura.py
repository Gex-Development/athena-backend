import logging

import httpx
import pytest

from athena.config.settings import Settings
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from tests.chatwoot_falso import CLIENTE, conversa

CAMINHO, CAIXAS = "/conversations/702", "/inboxes"


def configurar(caixas="62"):
    return Settings(
        database_url="postgresql://u:s@h/db",
        chatwoot_api_url="https://chat.exemplo.com",
        chatwoot_conta=1,
        chatwoot_api_token="token-inventado",
        chatwoot_caixas=caixas,
        chatwoot_caixas_atendimento="",
    )


def buscar(*respostas, caixas="62", numero=702):
    fila, caminhos = iter(respostas), []

    def responder(pedido):
        caminhos.append(pedido.url.path.removeprefix("/api/v1/accounts/1"))
        status, corpo = next(fila)
        return httpx.Response(status, json=corpo)

    http = httpx.Client(transport=httpx.MockTransport(responder))
    try:
        return ClienteLeitura(configurar(caixas), http).conversa(numero, Prazo()), caminhos
    except FalhaChatwoot as falha:
        return falha, caminhos


def test_conversa_da_caixa_declarada_e_lida_sem_dado_no_log(caplog):
    with caplog.at_level(logging.DEBUG):
        lida, caminhos = buscar((200, conversa(702)), caixas="5,62")

    assert (lida.numero, lida.caixa, lida.contato.email) == (702, 62, CLIENTE)
    assert caminhos == [CAMINHO]
    assert "GET /conversations/{numero} ok" in caplog.text
    assert not [dado for dado in (CLIENTE, "Ana", "702", "token-inventado") if dado in caplog.text]


@pytest.mark.parametrize("campos", [{"inbox_id": 70}, {"inbox_id": 6}, {"account_id": 3}])
def test_conversa_fora_do_permitido_vira_nada(campos):
    assert buscar((200, conversa(702, **campos))) == (None, [CAMINHO])


@pytest.mark.parametrize("status", [401, 403, 404])
def test_conversa_que_o_chatwoot_nao_entrega_vira_nada(status):
    assert buscar((status, {}), (200, {"payload": []})) == (None, [CAMINHO, CAIXAS])


@pytest.mark.parametrize("primeiro", [401, 404])
@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_acesso_errado_nao_vira_conversa_inexistente(primeiro, status):
    falha, caminhos = buscar((primeiro, {}), (status, {}))

    assert (falha.status, caminhos) == (status, [CAMINHO, CAIXAS])
    assert falha.__context__ is None


@pytest.mark.parametrize("status", [400, 408, 500])
def test_falha_do_servidor_nao_vira_conversa_inexistente(status):
    falha, caminhos = buscar((status, {}))

    assert (falha.status, caminhos) == (status, [CAMINHO])


@pytest.mark.parametrize("corpo", [[], {}, conversa(999), conversa(702, inbox_id=None)])
def test_resposta_fora_do_formato_ou_de_outra_conversa_falha(corpo):
    falha, caminhos = buscar((200, corpo))

    assert (falha.codigo, caminhos) == ("resposta_invalida", [CAMINHO])


def test_sem_caixa_declarada_nenhum_pedido_sai():
    assert buscar(caixas="") == (None, [])


@pytest.mark.parametrize("numero", [0, -1, 10**10, True, None, "702/messages"])
def test_numero_invalido_nenhum_pedido_sai(numero):
    falha, caminhos = buscar(numero=numero)

    assert (falha.codigo, caminhos) == ("rota_recusada", [])


def test_cliente_de_leitura_so_le():
    transporte = ClienteLeitura(configurar(), httpx.Client())._transporte

    assert transporte._rotas == (Rota("GET", "/conversations/{numero}"), Rota("GET", "/inboxes"))
