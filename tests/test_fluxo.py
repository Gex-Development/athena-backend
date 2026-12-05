import asyncio
import logging
import traceback
from types import SimpleNamespace

import pytest
from agno.run.base import RunStatus

from athena.agentes import fluxo
from athena.agentes.modelos import Rascunho, SaidaGuarda
from athena.agentes.passo import Execucao, FalhaDoPasso
from athena.ia.openrouter import ErroModelo
from athena.main import agent_os
from tests.fluxo_falso import TEXTO, entrada, mensagem
from tests.portas_falsas import PortasFalsas
from tests.test_etapas_fluxo import classificada
from tests.test_passo_fluxo import Trilha
from tests.test_regras_fluxo import classe, irritacao

MEIO = [("classificacao", "classificada"), ("pedido", "pedido_buscado")]
COMUNS = ("risco", "conhecimento", "oferta", "redacao", "checagem")
FIM = [*((passo, "passo") for passo in COMUNS), ("decisao", "sugerida")]
ROTA = [("guarda", "passo"), *MEIO, *FIM]
VALOR_INVENTADO = Rascunho(texto="We can refund US$ 77.00.")


def atravessar(falsas=None, conversa=None, trilha=None):
    trilha, falsas = Trilha() if trilha is None else trilha, falsas or PortasFalsas()
    execucao = Execucao("v3.4", trilha.anotar)
    resultado = asyncio.run(fluxo.atender(falsas.portas, execucao, conversa or entrada()))
    return resultado, trilha, falsas


def test_conversa_atravessa_todos_os_passos_e_termina_em_uma_nota_privada():
    resultado, trilha, falsas = atravessar()

    assert (resultado, trilha.resumo) == ("sugerida", ROTA)
    assert len(falsas.notas) == 1
    dados = {m.passo.value: m.completo() for m in trilha}
    risco = {"celula": "retencao", "prioridade": "P3", "risco": 0.28, "irritacao": 2}
    assert dados["risco"].items() >= risco.items()
    assert (dados["conhecimento"]["trechos"], dados["redacao"]["razao"]) == (0, None)
    assert (float(dados["oferta"]["percentual"]), dados["oferta"]["precisaHumano"]) == (0.05, False)
    assert (dados["checagem"]["aprovada"], dados["decisao"]["motivo"]) == (True, "ok")
    com_custo = [passo for passo, d in dados.items() if d.get("custoUsd")]
    assert com_custo == ["classificacao", "pedido", "risco", "redacao"]
    assert all((d["canal"], d["fila"], d["contato"]) == ("email", 5, 12) for d in dados.values())
    for segredo in (TEXTO, "AB12CD34", "ana@exemplo.com", "Dear"):
        assert segredo not in str(dados)


def test_a_mesma_entrada_segue_a_mesma_rota():
    voltas = [atravessar() for _ in range(3)]
    vistos = [(r, [m.completo() for m in t], f.pedidos["gravar"]) for r, t, f in voltas]

    assert vistos[0] == vistos[1] == vistos[2]


def test_barrada_para_na_guarda_sem_chamar_ninguem():
    resultado, trilha, falsas = atravessar(conversa=entrada(recentes=[mensagem(minutos=2)]))

    assert (resultado, trilha.resumo) == ("barrada", [("guarda", "barrada_flood")])
    assert trilha[0].completo()["motivo"] == "duplicada"
    assert not any(falsas.pedidos.values())


@pytest.mark.parametrize("original", [None, 70])
def test_contato_no_teto_de_custo_vai_para_uma_pessoa_sem_gastar_mais(original):
    falsas = PortasFalsas(teto_estourou=True, original=original and (original, "link"))
    resultado, trilha, falsas = atravessar(falsas, entrada(original=original))

    assert (resultado, trilha.resumo) == ("devolvida_humano", [("guarda", "devolvida_humano")])
    assert trilha[0].completo()["motivo"] == "teto_custo"
    assert falsas.pedidos.pop("teto_estourou") == [12]
    assert len(falsas.pedidos.pop("em_rajada")) == 1
    assert not any(falsas.pedidos.values())


def test_teto_sem_resposta_falha_na_guarda_sem_gastar():
    falsas = PortasFalsas(teto_estourou=None)
    with pytest.raises(FalhaDoPasso, match="^guarda:ValidationError$"):
        atravessar(falsas)

    assert falsas.pedidos["classificar"] == []


@pytest.mark.parametrize(
    ("porta", "passo"),
    [
        ("teto_estourou", "guarda"),
        ("classificar", "classificacao"),
        ("buscar_pedido", "pedido"),
        ("medir", "risco"),
        ("conhecimento", "conhecimento"),
        ("redigir", "redacao"),
        ("gravar", "decisao"),
    ],
)
def test_falha_de_qualquer_porta_para_o_fluxo_sem_texto(porta, passo, caplog, capsys):
    trilha, falsas = Trilha(), PortasFalsas(**{porta: ErroModelo(TEXTO)})
    with caplog.at_level(logging.DEBUG), pytest.raises(FalhaDoPasso) as falha:
        atravessar(falsas, trilha=trilha)

    assert str(falha.value) == f"{passo}:ErroModelo"
    assert [p for p, tipo in trilha.resumo if tipo == "falhou"] == [passo]
    assert "sugerida" not in [tipo for _, tipo in trilha.resumo]
    assert len(falsas.notas) == (porta == "gravar")
    saida = capsys.readouterr()
    for onde in (caplog.text, saida.out, saida.err, *traceback.format_exception(falha.value)):
        assert TEXTO not in onde


@pytest.mark.parametrize("razao", ["so_humano", "falta_dado", "reprovado"])
def test_redacao_sem_texto_grava_a_razao_e_vai_para_uma_pessoa(razao):
    resultado, trilha, falsas = atravessar(PortasFalsas(redigir=Rascunho(sem_texto=razao)))

    assert resultado == "devolvida_humano"
    assert trilha.resumo == [*ROTA[:8], ("decisao", "devolvida_humano")]
    redacao, checagem = trilha[6].completo(), trilha[7].completo()
    assert (redacao["razao"], checagem["aprovada"], len(falsas.notas)) == (razao, False, 1)


def test_conferencia_que_barra_e_motivo_sem_oferta_aparecem_nos_eventos():
    lida, do_sac = classificada(classe("entrega_pedido")), irritacao(2, celula="sac")
    falsas = PortasFalsas(classificar=lida, medir=do_sac, redigir=VALOR_INVENTADO)
    resultado, trilha, _ = atravessar(falsas)

    assert resultado == "devolvida_humano"
    assert trilha[5].completo()["semOferta"] == "motivo"
    assert (trilha[7].tipo.value, trilha[7].completo()["problemas"]) == ("checagem_barrou", 1)
    assert trilha[8].completo()["motivo"] == "checagem"


@pytest.mark.parametrize(
    "saida",
    [
        None,
        SimpleNamespace(status=RunStatus.completed, content=None),
        SimpleNamespace(status=RunStatus.completed, content=SaidaGuarda(barrada=False)),
        SimpleNamespace(status=RunStatus.error, content=SaidaGuarda(barrada=True)),
        RuntimeError(TEXTO),
    ],
)
def test_fluxo_que_termina_sem_decisao_falha(saida, monkeypatch):
    class FluxoFalso:
        async def arun(self, _):
            if isinstance(saida, Exception):
                raise saida
            return saida

    monkeypatch.setattr(fluxo, "criar_fluxo", lambda *_: FluxoFalso())
    with pytest.raises(FalhaDoPasso) as falha:
        atravessar()

    erro = "RuntimeError" if isinstance(saida, Exception) else "SemSaida"
    assert str(falha.value) == f"fluxo:{erro}"
    assert TEXTO not in "".join(traceback.format_exception(falha.value))


def test_cancelamento_de_fora_passa_e_nao_vira_falha():
    async def rodar():
        chegou = asyncio.Event()

        async def travar(_):
            chegou.set()
            await asyncio.sleep(60)

        portas, execucao = PortasFalsas(redigir=travar).portas, Execucao("v3.4", Trilha().anotar)
        tarefa = asyncio.create_task(fluxo.atender(portas, execucao, entrada()))
        await chegou.wait()
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    asyncio.run(rodar())


def test_prazo_de_cada_passo():
    prazos, execucao = {}, Execucao("v3.4", Trilha().anotar)

    def montar(etapa):
        prazos[etapa.passo.value] = etapa.segundos
        return execucao.montar(etapa)

    fluxo.criar_fluxo(PortasFalsas().portas, SimpleNamespace(montar=montar))

    segundos = [35, 30, 40, 30, 10, 5, 114, 5, 90]
    assert prazos == dict(zip([passo for passo, _ in ROTA], segundos, strict=True))


def test_fluxo_nao_grava_em_banco_do_agno_nem_manda_telemetria():
    criado = fluxo.criar_fluxo(PortasFalsas().portas, Execucao("v3.4", Trilha().anotar))

    assert (criado.db, criado.telemetry) == (None, False)
    assert not agent_os.workflows
    assert not agent_os.agents
