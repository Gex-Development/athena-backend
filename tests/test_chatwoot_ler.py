import logging

import httpx
import pytest

from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.ler import ler_conversa
from athena.ferramentas.chatwoot.rotas import Prazo
from athena.ferramentas.registro import ErroEntrada
from tests.chatwoot_falso import Chatwoot, conversa, mensagem
from tests.test_chatwoot_leitura import configurar

CARTAO = "4111 1111 1111 1111"


def usar(consulta, falso, **argumentos):
    return consulta(ClienteLeitura(configurar(), falso.http), argumentos, Prazo())


def ler(falso, **argumentos):
    return usar(ler_conversa, falso, **{"conversa": 702} | argumentos)


def com_mensagens(*mensagens):
    falso = Chatwoot([conversa(702)])
    falso.mensagens[702] = list(mensagens)
    return falso


def test_conversa_vem_inteira_em_ordem_com_quem_escreveu(caplog):
    falso = com_mensagens(
        mensagem(1),
        mensagem(2, message_type=1, sender={"type": "user"}, private=True),
        mensagem(3, message_type=1, sender={"type": "agent_bot"}),
        mensagem(4, message_type=2, sender=None),
    )

    with caplog.at_level(logging.DEBUG):
        saida = ler(falso, conversa="#702")

    assert (saida["conversa"]["conversa"], saida["conversa"]["caixa"]) == (702, "Caixa de Teste")
    assert (saida["total_mensagens"], saida["mostrando"], "notas" in saida) == (4, 4, False)
    assert saida["mensagens"][0] == {"de": "cliente", "em": "21/09/2026 11:13", "texto": "texto 1"}
    assert [m["de"] for m in saida["mensagens"]] == ["cliente", "agente", "bot", "sistema"]
    assert [m.get("nota_interna") for m in saida["mensagens"]] == [None, True, None, None]
    assert {pedido.method for pedido in falso.pedidos} == {"GET"}
    log = caplog.text.lower()
    assert not [dado for dado in ("inventada", "99998888", "texto 1") if dado in log]


def test_texto_e_anexo_saem_mascarados_antes_do_corte_e_sem_endereco():
    foto = {"file_type": "image", "data_url": f"https://chat.exemplo.com/{CARTAO}.png"}
    longo = {"file_type": "file", "data_url": f"https://chat.exemplo.com/{'n' * 130}"}
    anexos = [foto, longo, {"file_type": "location"}]
    [lida] = ler(com_mensagens(mensagem(1, content="a" * 1_990 + CARTAO, attachments=anexos)))[
        "mensagens"
    ]

    assert lida["texto"] == "a" * 1_990 + "[cartão fi […mensagem cortada]"
    assert lida["anexos"] == ["[cartão final 1111].png", "n" * 120 + "…", "localização"]


def test_limite_padrao_oitenta_no_maximo_duzentas_e_sem_total_inventado():
    falso = com_mensagens(*map(mensagem, range(1, 301)))

    saida = ler(falso)

    assert (saida["mensagens"][-1]["texto"], "total_mensagens" in saida) == ("texto 300", False)
    assert saida["notas"] == ["Mostrando as 80 mensagens mais recentes; pode haver outras."]
    assert ler(falso, limite=999)["mostrando"] == 200


def test_transcricao_grande_perde_as_mais_antigas():
    saida = ler(com_mensagens(*(mensagem(n, content="a" * 3_000) for n in range(1, 21))))

    nota = "As 6 mensagens mais antigas deste trecho ficaram de fora por tamanho."
    assert (saida["mostrando"], saida["notas"]) == (14, [nota])


def test_nota_de_recentes_conta_so_as_mostradas():
    saida = ler(com_mensagens(*(mensagem(n, content="a" * 3_000) for n in range(1, 301))))

    assert saida["mostrando"] == 14
    assert saida["notas"][0] == "Mostrando as 14 mensagens mais recentes; pode haver outras."


def test_inexistente_e_de_caixa_proibida_dao_a_mesma_resposta():
    inexistente = Chatwoot([])
    inexistente.fixas["/conversations/702"] = httpx.Response(404)

    for falso in (inexistente, Chatwoot([conversa(702, inbox_id=70)])):
        nota = "Conversa #702 não encontrada nas caixas liberadas do Chatwoot."
        assert ler(falso) == {"conversa": None, "nota": nota}


def test_numero_invalido_explica_e_nada_sai():
    falso = Chatwoot([])

    with pytest.raises(ErroEntrada, match="inteiro positivo"):
        ler(falso, conversa="abc")
    assert falso.pedidos == []
