import logging

import httpx
import pytest

from athena.ferramentas.chatwoot.busca import buscar_conversas
from athena.ferramentas.chatwoot.formatos import telefone_confere
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot
from athena.ferramentas.registro import ErroEntrada
from tests.chatwoot_falso import CLIENTE, Chatwoot, contato, conversa
from tests.test_chatwoot_ler import usar


def buscar(falso, **argumentos):
    return usar(buscar_conversas, falso, **argumentos)


def numeros(saida):
    return [c["conversa"] for c in saida["conversas"]]


def do_contato(numero, contato_id=5, **campos):
    meta = {"channel": "Channel::TwilioSms", "sender": contato(contato_id)}
    return conversa(numero, meta=meta, **campos)


def montar(conversas=(), contatos=()):
    falso = Chatwoot(conversas)
    falso.contatos = list(contatos)
    return falso


@pytest.mark.parametrize(
    ("informado", "gravado", "confere"),
    [
        ("11 9999-8888", "+5511999998888", True),
        ("99998888", "+5511999998888", True),
        ("21 99999-8888", "+5511999998888", False),
        ("(305) 555-0123", "+13055550123", True),
        ("(212) 555-0123", "+13055550123", False),
        ("5550123", "5550123", False),
    ],
)
def test_telefone_confere_em_qualquer_formato(informado, gravado, confere):
    assert telefone_confere(informado, gravado) is confere


@pytest.mark.parametrize(
    "argumentos",
    [{"telefone": "(11) 99999-8888"}, {"email": CLIENTE.upper()}, {"nome": "inventada"}],
)
def test_acha_pelo_telefone_email_ou_nome_as_recentes_primeiro(argumentos, caplog):
    proibida = do_contato(4, inbox_id=70)
    falso = montar([do_contato(1), do_contato(2, 6), proibida], [contato(5), contato(6)])

    with caplog.at_level(logging.DEBUG):
        saida = buscar(falso, **argumentos)

    assert (numeros(saida), list(saida)) == ([2, 1], ["conversas", "horarios"])
    assert saida["conversas"][1] == {
        "conversa": 1,
        "conta": 1,
        "status": "aberta",
        "caixa": "Caixa de Teste",
        "canal": "Twilio (SMS/WhatsApp)",
        "contato": {"nome": "Ana Inventada", "email": CLIENTE, "telefone": "+5511999998888"},
        "criada_em": "21/09/2026 11:13",
        "ultima_atividade": "21/09/2026 11:13",
    }
    assert {pedido.method for pedido in falso.pedidos} == {"GET"}
    assert not [dado for dado in ("inventada", "99998888") if dado in caplog.text.lower()]


def test_pelo_numero_os_dados_combinam_e_a_caixa_proibida_nao_aparece():
    falso = montar([do_contato(1), do_contato(2, inbox_id=70)])

    assert numeros(buscar(falso, conversa="#1", email=CLIENTE)) == [1]
    assert numeros(buscar(falso, conversa=1, nome="Bruno")) == []
    assert "Nenhuma conversa" in buscar(falso, conversa=2)["nota"]


def test_limite_de_conversas_padrao_dez_e_no_maximo_vinte():
    falso = montar([do_contato(n, 5 + n % 2) for n in range(1, 26)], [contato(5), contato(6)])

    saida = buscar(falso, email=CLIENTE)
    assert numeros(saida) == list(range(25, 15, -1))
    assert saida["nota"] == "Mostrando 10 de 25 conversas (limite até 20)."
    assert len(numeros(buscar(falso, email=CLIENTE, limite=99))) == 20


@pytest.mark.parametrize(("total", "ha_mais"), [(0, False), (20, False), (21, True)])
def test_sem_conversa_diz_que_nao_achou_e_se_pode_haver_mais(total, ha_mais):
    saida = buscar(montar(contatos=[contato(n + 1) for n in range(total)]), nome="Ana")

    assert (saida["conversas"], saida["nota"].startswith("Nenhuma")) == ([], True)
    assert ("Pode haver" in saida["nota"]) is ha_mais


def test_falha_em_um_contato_nao_esconde_os_outros():
    falso = montar([do_contato(1), do_contato(2, 6)], [contato(5), contato(6)])
    falso.fixas["/contacts/6/conversations"] = httpx.Response(404)

    saida = buscar(falso, email=CLIENTE)
    assert (numeros(saida), "Pode haver" in saida["nota"]) == ([1], True)

    falso.fixas["/contacts/5/conversations"] = httpx.Response(500)
    with pytest.raises(FalhaChatwoot):
        buscar(falso, email=CLIENTE)


@pytest.mark.parametrize(
    ("argumentos", "mensagem"),
    [
        ({}, "Informe telefone, e-mail, nome"),
        ({"conversa": 0}, "inteiro positivo"),
        ({"telefone": "123"}, "Telefone curto"),
        ({"email": "ana"}, "E-mail inválido"),
        ({"nome": "A"}, "Nome curto"),
    ],
)
def test_sem_dado_valido_explica_e_nada_sai(argumentos, mensagem):
    falso = Chatwoot([])

    with pytest.raises(ErroEntrada, match=mensagem):
        buscar(falso, **argumentos)
    assert falso.pedidos == []
