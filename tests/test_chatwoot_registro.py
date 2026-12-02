import json
import logging

import httpx
import pytest

from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.registro import ferramentas_chatwoot
from athena.ferramentas.registro import FALHA, rodar
from tests.chatwoot_falso import CLIENTE, contato, conversa, mensagem
from tests.test_chatwoot_busca import montar
from tests.test_chatwoot_leitura import configurar


@pytest.mark.parametrize(
    ("nome", "entradas", "argumentos", "campo"),
    [
        ("buscar_conversas", "telefone email nome conversa limite", {"nome": "Ana"}, "conversas"),
        ("ler_conversa", "conversa limite", {"conversa": 702}, "mensagens"),
        ("contato", "telefone email", {"email": CLIENTE}, "contatos"),
    ],
)
def test_a_ferramenta_da_v1_responde_e_a_falha_vira_aviso_sem_dado(
    nome, entradas, argumentos, campo, caplog
):
    falso = montar([conversa(702)], [contato(5)])
    falso.mensagens[702] = [mensagem(1)]
    prontas = ferramentas_chatwoot(ClienteLeitura(configurar(), falso.http))
    ferramenta = {f.nome: f for f in prontas}[f"chatwoot_{nome}"]

    assert list(ferramenta.propriedades) == entradas.split()
    assert len(json.loads(rodar(ferramenta, argumentos))[campo]) == 1

    recusa = httpx.Response(422, text=CLIENTE)
    falso.fixas = {"/contacts/search": recusa, "/conversations/702": recusa}
    with caplog.at_level(logging.DEBUG):
        assert json.loads(rodar(ferramenta, argumentos)) == {"erro": FALHA}
    assert "ana.inventada" not in caplog.text


def test_a_busca_avisa_que_nao_procura_no_texto_das_mensagens():
    buscar, *_ = ferramentas_chatwoot(None)

    assert "alcance dessa busca no histórico não foi verificado" in buscar.descricao
