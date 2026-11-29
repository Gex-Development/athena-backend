import logging

import httpx
import pytest

from athena.config.settings import Settings
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.modelos import Conversa, ler
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from tests.chatwoot_falso import CLIENTE, conversa, mensagem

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


@pytest.mark.parametrize("numero", [0, -1, 10**10, True, None, "702", "702/messages"])
def test_numero_invalido_nenhum_pedido_sai(numero):
    falha, caminhos = buscar(numero=numero)

    assert (falha.codigo, caminhos) == ("rota_recusada", [])


def test_cliente_de_leitura_so_le():
    transporte = ClienteLeitura(configurar(), httpx.Client())._transporte

    modelos = (
        "/conversations/{numero}",
        "/conversations/{numero}/messages",
        "/contacts/search",
        "/contacts/{id}/conversations",
        "/inboxes",
    )
    assert transporte._rotas == tuple(Rota("GET", modelo) for modelo in modelos)


def ler_mensagens(itens, limite=80, caixas="62", repetidas=0, vence=0, **campos):
    pedidos, prazo = [], Prazo()

    def responder(pedido):
        pedidos.append(pedido.url.raw_path.decode().removeprefix("/api/v1/accounts/1"))
        if len(pedidos) == vence:
            prazo._fim = 0.0
        antes = int(pedido.url.params.get("before", 10**9))
        pagina = [item for item in itens if repetidas or item["id"] < antes]
        tamanho = repetidas if antes < 10**9 and repetidas else 20
        return httpx.Response(200, json={"payload": pagina[-tamanho:]})

    http = httpx.Client(transport=httpx.MockTransport(responder))
    lida = ler(Conversa, conversa(702, **campos))
    try:
        return ClienteLeitura(configurar(caixas), http).mensagens(lida, limite, prazo), pedidos
    except (FalhaChatwoot, ValueError) as falha:
        return falha, pedidos


@pytest.mark.parametrize(
    ("total", "limite", "vistas", "completa", "cursores"),
    [
        (0, 80, 0, True, []),
        (19, 80, 19, True, []),
        (45, 80, 45, True, [26, 6]),
        (40, 80, 40, True, [21, 1]),
        (45, 30, 30, False, [26]),
        (40, 40, 40, False, [21]),
        (45, 44, 44, False, [26, 6]),
        (45, 45, 45, True, [26, 6]),
        (2, 1, 1, False, []),
    ],
)
def test_paginas_vao_ate_o_limite_ou_ate_o_fim(total, limite, vistas, completa, cursores):
    pagina, pedidos = ler_mensagens([mensagem(n) for n in range(1, total + 1)], limite)

    assert [m.id for m in pagina.itens] == list(range(total - vistas + 1, total + 1))
    assert pagina.completa is completa
    paginas = [f"{CAMINHO}/messages?before={cursor}" for cursor in cursores]
    assert pedidos == [f"{CAMINHO}/messages", *paginas]


@pytest.mark.parametrize("repetidas", [20, 5])
def test_servidor_que_ignora_a_pagina_nao_prende_a_leitura(repetidas):
    pagina, pedidos = ler_mensagens([mensagem(n) for n in range(1, 21)], repetidas=repetidas)

    assert (len(pagina.itens), pagina.completa, len(pedidos)) == (20, False, 2)


def test_mensagem_de_outra_caixa_sai_nao_conta_no_limite_e_marca_incompleta():
    itens = [mensagem(n, inbox_id=62 if n < 3 else 70) for n in range(1, 31)]

    pagina, pedidos = ler_mensagens(itens, 5)

    assert ([m.id for m in pagina.itens], pagina.completa, len(pedidos)) == ([1, 2], False, 2)
    assert "texto" not in repr(pagina)


def test_mensagens_saem_na_ordem_da_data_depois_do_id_e_sem_repetir():
    antiga, empate = mensagem(3, created_at=1_780_000_000), mensagem(2, created_at=1_790_000_001)
    itens = [empate, antiga, mensagem(1), antiga]
    pagina, _ = ler_mensagens(itens)

    assert ([m.id for m in pagina.itens], pagina.completa) == ([3, 1, 2], True)
    assert [m.id for m in ler_mensagens(itens, 2)[0].itens] == [1, 2]


@pytest.mark.parametrize("campos", [{"conversation_id": 703}, {"private": None}, {}])
def test_falha_na_segunda_pagina_derruba_a_leitura_inteira(campos):
    itens = [mensagem(1, **campos), *map(mensagem, range(2, 26))]

    falha, pedidos = ler_mensagens(itens, vence=0 if campos else 2)

    assert (falha.codigo, len(pedidos)) == ("resposta_invalida" if campos else "tempo", 2)


@pytest.mark.parametrize("campos", [{"inbox_id": 70}, {"account_id": 3}, {"caixas": ""}])
def test_mensagens_de_conversa_proibida_nem_saem(campos):
    falha, pedidos = ler_mensagens([mensagem(1)], **campos)

    assert (falha.codigo, pedidos) == ("rota_recusada", [])


@pytest.mark.parametrize("limite", [0, -1, True, 1.0, float("nan"), None, "80"])
def test_limite_invalido_nenhum_pedido_sai(limite):
    falha, pedidos = ler_mensagens([mensagem(1)], limite)

    assert (type(falha), pedidos) == (ValueError, [])
