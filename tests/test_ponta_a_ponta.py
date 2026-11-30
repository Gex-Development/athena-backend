import logging

import pytest

from athena.agentes.modelos import GravacaoRecusada
from athena.eventos.registro import listar
from athena.ferramentas.contratos import Confianca, SaidaClassificacao, SaidaGravacao
from athena.ia.openrouter import ErroModelo
from tests.fluxo_falso import fala
from tests.portas_falsas import PortasFalsas
from tests.test_entrada_chatwoot import TEXTO, carga
from tests.test_regras_fluxo import classe
from tests.test_webhook import cliente, engine, entregar
from tests.test_worker import da_fila, ler, mensagem, oficina, precisa_banco, tipos
from tests.test_worker_laco import trabalhar_ate

__all__ = ["cliente", "engine"]
pytestmark = precisa_banco
ROTA = [
    "recebida",
    "passo",
    "classificada",
    "pedido_buscado",
    "passo",
    "passo",
    "passo",
    "passo",
    "passo",
    "sugerida",
]


@pytest.fixture
def sem_vazamento(engine, caplog, capfd):
    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="athena"):
        yield
    saida = capfd.readouterr()
    guardado = "".join(str(e.dados) for e in listar(engine))
    escrito = "".join(map(logging.Formatter().format, caplog.get_records("call")))
    assert "Item" in escrito and guardado
    for onde in (guardado, saida.out, saida.err, escrito):
        assert "quero cancelar" not in onde
        assert "ana@exemplo.com" not in onde


def atender(engine, falsas, terminados=1):
    async def carregar(item):
        lida = mensagem(TEXTO, conversa=item.conversa_id)
        return da_fila(item, mensagem=lida, falas=[fala(TEXTO)])

    estados = [("concluida",)] * terminados
    trabalhar_ate(oficina(engine, falsas, carregar), lambda: ler(engine, "estado") == estados)


def test_conversa_de_teste_vai_do_webhook_a_uma_nota_privada(cliente, engine, sem_vazamento):
    falsas = PortasFalsas()
    assert entregar(cliente).status_code == 200
    assert entregar(cliente).status_code == 200
    atender(engine, falsas)
    assert entregar(cliente).status_code == 200

    assert ler(engine, "estado") == [("concluida",)]
    assert len(falsas.notas) == 1
    assert falsas.pedidos["gravar"][0].conversa_id == 77
    assert sorted(tipos(engine)) == sorted(ROTA)
    assert (tipos(engine)[0], tipos(engine)[-1]) == ("recebida", "sugerida")
    eventos = listar(engine, conversa_id=77)
    assert sum(e.dados.get("custoUsd", 0) for e in eventos) == pytest.approx(0.04)


def test_duas_mensagens_iguais_seguem_a_mesma_rota(cliente, engine):
    falsas = PortasFalsas()
    entregar(cliente)
    entregar(cliente, carga(id=901, conversation={"id": 78, "inbox_id": 62}))

    atender(engine, falsas, terminados=2)

    rotas = [sorted(tipos(engine, conversa_id=conversa)) for conversa in (77, 78)]
    assert rotas[0] == rotas[1] == sorted(ROTA)
    assert falsas.notas[0] == falsas.notas[1]


def test_passo_que_falha_uma_vez_volta_da_fila_e_termina_em_uma_nota(
    cliente, engine, sem_vazamento, monkeypatch
):
    monkeypatch.setattr("athena.fila.ESPERAS", (0, 0, 0))
    padrao = PortasFalsas().respostas["redigir"]
    falsas = PortasFalsas(redigir=[ErroModelo(TEXTO), padrao])
    entregar(cliente)

    atender(engine, falsas)

    assert ler(engine, "tentativas, falha_passo, falha_erro") == [(2, "redacao", "ErroModelo")]
    assert len(falsas.notas) == 1
    assert tipos(engine).count("falhou") == 1
    assert tipos(engine)[-1] == "sugerida"


@pytest.mark.parametrize(
    ("trocas", "motivo"),
    [
        (
            {
                "classificar": SaidaClassificacao(
                    classificacao=classe("saude", Confianca.A_CONFIRMAR), custo_usd=0.0
                )
            },
            "so_humano",
        ),
        (
            {"gravar": [GravacaoRecusada(), SaidaGravacao(gravados=["nota_privada"])]},
            "nota_recusada",
        ),
        ({"teto_estourou": True}, "teto_custo"),
    ],
)
def test_caso_de_humano_termina_devolvido_sem_repetir(
    cliente, engine, sem_vazamento, trocas, motivo
):
    entregar(cliente)

    atender(engine, PortasFalsas(**trocas))

    eventos = listar(engine, conversa_id=77)
    ultimo = eventos[0]
    assert not any("dadosRecusados" in e.dados for e in eventos)
    assert (ultimo.tipo.value, ultimo.dados["motivo"]) == ("devolvida_humano", motivo)
    assert ler(engine, "tentativas") == [(1,)]


def test_mensagem_de_outra_caixa_nunca_chega_ao_fluxo(cliente, engine):
    fora = carga(inbox={"id": 63}, conversation={"id": 77, "inbox_id": 63})
    assert entregar(cliente, fora).status_code == 200

    assert ler(engine) == []
