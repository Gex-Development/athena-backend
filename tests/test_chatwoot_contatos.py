import logging

import httpx
import pytest

from athena.ferramentas.chatwoot import leitura
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from tests.chatwoot_falso import CLIENTE, contato, conversa
from tests.test_chatwoot_leitura import configurar


class Leitor(ClienteLeitura):
    def __init__(self, *paginas, caixas="62", status=200):
        self.pedidos, self.status = [], status

        def responder(pedido):
            self.pedidos.append(pedido)
            numero = int(pedido.url.params.get("page", 1))
            return httpx.Response(self.status, json={"payload": paginas[numero - 1]})

        transporte = httpx.MockTransport(responder)
        super().__init__(configurar(caixas), httpx.Client(transport=transporte))

    def buscar(self, termo=CLIENTE, paginas=3):
        pagina = self.contatos(termo, paginas, Prazo())
        return [c.id for c in pagina.itens], pagina.completa, len(self.pedidos)


def test_busca_de_contato_so_das_caixas_declaradas_e_sem_dado_no_log(caplog):
    vazio = contato(3, contact_inboxes=[{"inbox": None}, {}])
    leitor = Leitor([contato(1, 62, 70), contato(2, 70), vazio, contato(4, contact_inboxes=[])])

    with caplog.at_level(logging.DEBUG):
        pagina = leitor.contatos(CLIENTE, 1, Prazo())

    assert ([c.id for c in pagina.itens], pagina.completa) == ([1], True)
    [pedido] = leitor.pedidos
    assert (pedido.method, pedido.url.path) == ("GET", "/api/v1/accounts/1/contacts/search")
    opcoes = {"sort": "-last_activity_at", "include_contact_inboxes": "true"}
    assert dict(pedido.url.params) == {"q": CLIENTE, "page": "1"} | opcoes
    for dado in (CLIENTE, "Ana", "99999"):
        assert dado not in repr(pagina) + caplog.text


@pytest.mark.parametrize(
    "campos",
    [
        *({"id": valor} for valor in (None, True, "2", 0)),
        {"name": 7},
        *({"contact_inboxes": valor} for valor in (None, {}, ["62"], [{"inbox": {"id": "62"}}])),
        {"contact_inboxes": "falta"},
    ],
)
def test_contato_fora_do_formato_some_e_marca_incompleta(campos):
    torto = {campo: valor for campo, valor in contato(2, **campos).items() if valor != "falta"}

    assert Leitor([torto, contato(1)]).buscar() == ([1], False, 1)


@pytest.mark.parametrize(
    ("total", "paginas", "lidos", "completa", "pedidos"),
    [
        (0, 3, 0, True, 1),
        (14, 3, 14, True, 1),
        (15, 3, 15, True, 2),
        (20, 3, 20, True, 2),
        (20, 1, 15, False, 1),
        (45, 3, 45, False, 3),
    ],
)
def test_busca_para_na_ultima_pagina_ou_no_limite(total, paginas, lidos, completa, pedidos):
    todos = [contato(n) for n in range(1, total + 1)]
    leitor = Leitor(*(todos[n : n + 15] for n in range(0, total + 1, 15)))

    assert leitor.buscar(paginas=paginas) == (list(range(1, lidos + 1)), completa, pedidos)


def test_contato_repetido_sai_uma_vez_e_marca_incompleta():
    cheia = [contato(n) for n in range(1, 16)]

    assert Leitor(cheia, [contato(15)]).buscar() == (list(range(1, 16)), False, 2)


@pytest.mark.parametrize(
    "pedido",
    [
        *({"termo": valor} for valor in ("", "  ", None, 7)),
        *({"paginas": valor} for valor in (0, -1, True, 1.0, None)),
    ],
)
def test_busca_invalida_nenhum_pedido_sai(pedido):
    leitor = Leitor([contato(1)])

    with pytest.raises(ValueError, match=next(iter(pedido))):
        leitor.buscar(**pedido)
    assert leitor.pedidos == []


def test_sem_caixa_declarada_nenhum_pedido_de_contato_sai():
    leitor = Leitor([contato(1)], caixas="")

    assert leitor.buscar() == ([], True, 0)
    assert leitor.conversas_do_contato(5, Prazo()) == leitura.Pagina((), True)
    assert (leitor.nome_da_caixa(62, Prazo()), leitor.pedidos) == (None, [])


def test_falha_na_busca_e_na_lista_de_conversas_sobe():
    leitor = Leitor([], status=404)

    with pytest.raises(FalhaChatwoot, match="nao_encontrado"):
        leitor.buscar()
    with pytest.raises(FalhaChatwoot, match="nao_encontrado"):
        leitor.conversas_do_contato(5, Prazo())
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        Leitor([contato(n) for n in range(1, 16)], None).buscar()


def test_conversas_do_contato_so_das_caixas_declaradas():
    leitor = Leitor([conversa(1), conversa(2, inbox_id=70), conversa(3, account_id=9)] * 2)

    pagina = leitor.conversas_do_contato(5, Prazo())

    assert ([c.numero for c in pagina.itens], pagina.completa) == ([1], True)
    assert leitor.pedidos[0].url.path == "/api/v1/accounts/1/contacts/5/conversations"
    todas = leitor.conversas_do_contato(5, Prazo(), todas_as_caixas=True)
    assert [c.numero for c in todas.itens] == [1, 2]


@pytest.mark.parametrize(("total", "completa"), [(19, True), (20, False)])
def test_lista_cheia_de_conversas_avisa_que_pode_haver_mais(total, completa):
    leitor = Leitor([conversa(n, inbox_id=62 + n % 2) for n in range(1, total + 1)])

    pagina = leitor.conversas_do_contato(5, Prazo())

    assert (len(pagina.itens), pagina.completa) == (total // 2, completa)


@pytest.mark.parametrize("meta", [{}, {"sender": None}, {"sender": {"id": 6}}])
def test_conversa_de_outro_contato_falha(meta):
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        Leitor([conversa(1), conversa(2, meta=meta)]).conversas_do_contato(5, Prazo())


@pytest.mark.parametrize("numero", [0, -1, 10**10, True, None, "5", "5/notes"])
def test_contato_invalido_nenhum_pedido_sai(numero):
    leitor = Leitor([])

    with pytest.raises(FalhaChatwoot, match="rota_recusada"):
        leitor.conversas_do_contato(numero, Prazo())
    assert leitor.pedidos == []


@pytest.mark.parametrize("metodo", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("final", ["", "/search", "/5", "/5/conversations"])
@pytest.mark.parametrize("corpo", [None, {"name": "Ana"}])
def test_nenhum_pedido_altera_contato(metodo, final, corpo):
    leitor = Leitor([])

    with pytest.raises(FalhaChatwoot, match="rota_recusada"):
        leitor._transporte.pedir(metodo, f"/contacts{final}", Prazo(), corpo=corpo)
    assert leitor.pedidos == []


def test_nome_da_caixa_declarada_fica_guardado_por_dez_minutos(monkeypatch):
    leitor = Leitor([{"id": 62, "name": "Teste"}, {"id": 70, "name": "Outra"}], caixas="62,80")
    agora = [1000.0]
    monkeypatch.setattr(leitura.time, "monotonic", lambda: agora[0])

    nomes = [leitor.nome_da_caixa(caixa, Prazo()) for caixa in (70, 62.0, [62], 62, 62, 80)]
    assert (nomes, len(leitor.pedidos)) == ([None, None, None, "Teste", "Teste", None], 1)
    leitor.status = 404
    for passam, pedidos in ((599, 1), (1, 2), (29, 2), (1, 3)):
        agora[0] += passam
        assert leitor.nome_da_caixa(62, Prazo()) == "Teste"
        assert len(leitor.pedidos) == pedidos


def test_caixa_fora_do_formato_fica_sem_nome():
    assert Leitor([{"id": 62, "name": None}]).nome_da_caixa(62, Prazo()) is None
