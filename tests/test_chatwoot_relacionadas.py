import time

import httpx
import pytest

from tests.chatwoot_falso import contato, conversa, mensagem
from tests.test_chatwoot_busca import do_contato, montar
from tests.test_chatwoot_ler import ler


def outras(saida):
    return [c["conversa"] for c in saida["outras_conversas_do_cliente"]]


def longas(numero):
    return [mensagem(n, conversation_id=numero, content="a" * 700) for n in range(1, 18)]


def test_junta_as_conversas_dos_contatos_com_o_mesmo_email_ou_telefone():
    resolvida, adiada = do_contato(703, 6, status="resolved"), do_contato(704, 7, status="snoozed")
    so_email, outro = contato(7, phone_number=None), contato(8, email=None, phone_number="+1305")
    falso = montar(
        [do_contato(702), resolvida, adiada, do_contato(705, 8), do_contato(706, inbox_id=70)],
        [contato(5), contato(6, email=None), so_email, outro],
    )
    falso.mensagens[703] = longas(703)

    saida = ler(falso)

    contagem = {"total": 3, "abertas": 1, "resolvidas": 1, "pendentes": 0, "adiadas": 1}
    assert (outras(saida), saida["conversas_do_cliente"]) == ([704, 703], contagem)
    lidas = saida["outras_conversas_do_cliente"][1]["mensagens"]
    assert (len(lidas), lidas[0]["texto"]) == (15, "a" * 600 + " […]")
    assert 'deste cliente: 1 resolvidas e 1 abertas" (e 1 adiadas). Não cite' in saida["leitura"]
    assert "notas" not in saida


@pytest.mark.parametrize(
    ("datas", "fim"),
    [
        ([1_790_000_000] * 3, "Diga também que as 3 abertas são todas do dia 21/09/2026."),
        ([int(time.time())] * 3, "Diga também que as 3 abertas são todas de hoje."),
        ([1_790_000_000] * 2, "Não cite as datas em que as conversas abertas"),
        ([1_790_000_000, 1_790_200_000, 1_790_000_000], "Não cite as datas"),
    ],
)
def test_o_dia_so_e_dito_com_mais_de_duas_abertas_no_mesmo_dia(datas, fim):
    conversas = [do_contato(702 + n, created_at=data) for n, data in enumerate(datas)]

    assert fim in ler(montar(conversas))["leitura"]


def test_conversa_unica_ou_sem_contato_nao_leva_instrucao():
    for campos in ({"sender": contato(5)}, {}):
        saida = ler(montar([conversa(702, meta=campos)]))

        assert (saida["conversas_do_cliente"]["total"], "leitura" in saida) == (1, False)


def test_so_quarenta_sao_lidas_e_lista_cheia_avisa_que_pode_haver_mais():
    conversas = [do_contato(n, 5 + n % 3) for n in range(1, 58)]
    contatos = [contato(n) for n in (5, 6, 7)]

    saida = ler(montar([do_contato(702), *conversas], contatos))

    assert (outras(saida), saida["conversas_do_cliente"]["total"]) == (list(range(57, 17, -1)), 58)
    assert saida["notas"][0].startswith("Pode haver outras conversas")
    assert "as outras 17 entram só na contagem" in saida["notas"][1]
    assert "Não cite as datas" in saida["leitura"]
    assert "Este cliente tem pelo menos 58 conversas" in saida["leitura"]


@pytest.mark.parametrize(
    ("proprio", "outro"),
    [("987654321", "+5521987654321"), ("+5521987654321", "987654321")],
)
def test_telefone_sem_ddd_nao_junta_outra_pessoa(proprio, outro):
    campos = {"email": None}
    meta = {"sender": contato(5, phone_number=proprio, **campos)}
    falso = montar([conversa(702, meta=meta), do_contato(703, 6)])
    falso.contatos = [contato(6, phone_number=outro, **campos)]

    assert ler(falso)["conversas_do_cliente"]["total"] == 1


def test_o_que_passa_do_tamanho_entra_so_na_contagem():
    falso = montar([do_contato(n) for n in range(698, 703)])
    falso.mensagens = {numero: longas(numero) for numero in range(698, 702)}

    saida = ler(falso)

    assert outras(saida) == [701, 700]
    assert "de 2 outras do cliente; as outras 2" in saida["notas"][0]


def test_falha_ao_ler_uma_das_outras_nao_perde_as_demais_nem_a_contagem():
    falso = montar([do_contato(n) for n in range(700, 703)])
    falso.fixas["/conversations/701/messages"] = httpx.Response(403)

    saida = ler(falso)

    assert (outras(saida), saida["conversas_do_cliente"]["abertas"]) == ([700], 3)
    assert "de 1 outras do cliente; as outras 1 entram só na contagem." in saida["notas"][0]
    assert "Este cliente tem 3 conversas" in saida["leitura"]
    assert "JUNTANDO esta e as 1 outras que vieram" in saida["leitura"]


def test_falha_ao_achar_as_outras_vira_nota():
    falso = montar([do_contato(701), do_contato(702)])
    falso.fixas["/contacts/search"] = httpx.Response(403)

    saida = ler(falso)

    assert saida["notas"] == ["Não consegui verificar agora as outras conversas deste cliente."]
    assert (saida["mostrando"], "conversas_do_cliente" in saida) == (0, False)
