import pytest

from athena.ferramentas.chatwoot.busca import consultar_contato
from athena.ferramentas.registro import ErroEntrada
from tests.chatwoot_falso import CLIENTE, Chatwoot, contato
from tests.test_chatwoot_busca import do_contato, montar, numeros
from tests.test_chatwoot_ler import usar

TELEFONE = "(11) 99999-8888"


def test_traz_as_cinco_conversas_recentes_de_cada_contato():
    contatos = [contato(6, email=None), contato(5)]
    falso = montar([do_contato(n) for n in range(1, 8)], contatos)

    saida = usar(consultar_contato, falso, telefone=TELEFONE, email=CLIENTE)

    com_conversas, sem_conversas = saida["contatos"]
    assert (com_conversas["id"], numeros(com_conversas)) == (5, [7, 6, 5, 4, 3])
    assert "contato" not in com_conversas["conversas"][0]
    dados = {"nome": "Ana Inventada", "telefone": "+5511999998888"}
    assert sem_conversas == {"id": 6, "conta": 1} | dados
    assert (saida["horarios"], "nota" in saida) == ("Horários de Brasília", False)


def test_mostra_ate_cinco_e_avisa_que_pode_haver_mais():
    falso = montar(contatos=[contato(n) for n in range(1, 7)])

    saida = usar(consultar_contato, falso, telefone=TELEFONE)

    assert [c["id"] for c in saida["contatos"]] == [1, 2, 3, 4, 5]
    assert "Pode haver" in saida["nota"]


@pytest.mark.parametrize(("permitidas", "nota"), [(0, True), (4, True), (5, False)])
def test_lista_cheia_do_contato_avisa_quando_faltam_conversas(permitidas, nota):
    conversas = [do_contato(n, inbox_id=62 if n <= permitidas else 70) for n in range(1, 21)]

    saida = usar(consultar_contato, montar(conversas, [contato(5)]), email=CLIENTE)

    assert len(saida["contatos"][0].get("conversas", [])) == permitidas
    assert ("Pode haver" in saida.get("nota", "")) is nota


def test_de_caixa_proibida_nao_aparece_e_sem_telefone_nem_email_explica():
    saida = usar(consultar_contato, montar(contatos=[contato(5, 70)]), email=CLIENTE)

    assert (saida["contatos"], saida["nota"][:14]) == ([], "Nenhum contato")
    with pytest.raises(ErroEntrada, match="telefone ou o e-mail"):
        usar(consultar_contato, Chatwoot([]), nome="Ana")
