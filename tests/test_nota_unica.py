import asyncio
import time

import pytest

from athena import worker
from athena.agentes.modelos import GravacaoIncerta, Rascunho
from athena.eventos.registro import TipoEvento, listar
from athena.ferramentas.contratos import SaidaGravacao
from athena.fila import abrir_gravacao, recuperar_vencidas, reivindicar, soltar
from athena.ia.openrouter import ErroModelo
from athena.worker import pegar, trabalhar
from tests.portas_falsas import PortasFalsas
from tests.test_fila_falhas import liberar, mudar, vencer
from tests.test_worker import CAIXAS, engine, ler, oficina, por, precisa_banco, processar_um, tipos

__all__ = ["engine"]
pytestmark = precisa_banco
GRAVADA = PortasFalsas().respostas["gravar"]
TEXTOS = [Rascunho(texto="Dear customer, text one."), Rascunho(texto="Dear customer, text two.")]


async def prender(*_):
    await asyncio.sleep(30)


def reprocessar(engine, falsas):
    recuperar_vencidas(engine, "fluxo", "PosseVencida")
    liberar(engine)
    return asyncio.run(pegar(oficina(engine, falsas), asyncio.Event()))


def test_concluir_que_falha_depois_da_nota_nao_vira_segunda_nota(engine, monkeypatch):
    def falhar(*_):
        raise RuntimeError("banco fora")

    por(engine)
    falsas = PortasFalsas(redigir=list(TEXTOS))
    with monkeypatch.context() as troca:
        troca.setattr(worker, "concluir", falhar)
        with pytest.raises(RuntimeError):
            processar_um(engine, falsas)
    vencer(engine)

    assert reprocessar(engine, falsas) is False
    assert ler(engine, "estado") == [("concluida",)]
    assert len(falsas.notas) == 1
    assert tipos(engine).count("sugerida") == 1
    assert "devolvida_humano" not in tipos(engine)


def test_prazo_que_vence_depois_da_nota_conclui_o_item(engine, monkeypatch):
    async def atender(portas, *_):
        await portas.gravar(None)
        await prender()

    monkeypatch.setattr(worker, "PRAZO_DO_FLUXO", 3.0)
    monkeypatch.setattr(worker, "atender", atender)
    por(engine)

    processar_um(engine)

    assert ler(engine) == [("concluida", "fluxo", "TimeoutError")]
    assert "devolvida_humano" not in tipos(engine)


def test_parada_durante_a_gravacao_espera_a_nota_e_conclui(engine, monkeypatch):
    monkeypatch.setattr(worker, "ESPERA_DA_PARADA", 0.1)
    falsas = PortasFalsas()

    async def rodar():
        comecou, parar = asyncio.Event(), asyncio.Event()

        async def gravar(_):
            comecou.set()
            await asyncio.to_thread(time.sleep, 0.8)
            return GRAVADA

        falsas.respostas["gravar"] = gravar
        laco = asyncio.create_task(trabalhar(oficina(engine, falsas), parar))
        await asyncio.wait_for(comecou.wait(), 15)
        parar.set()
        async with asyncio.timeout(10):
            await laco

    por(engine)

    asyncio.run(rodar())

    assert ler(engine, "estado, tentativas") == [("concluida", 1)]
    assert len(falsas.notas) == 1
    assert tipos(engine).count("sugerida") == 1


@pytest.mark.parametrize("reacao", [asyncio.CancelledError, ValueError])
def test_gravacao_sem_resposta_vai_para_humano_e_nunca_repete(engine, monkeypatch, reacao):
    async def reagir(_):
        try:
            await prender()
        except asyncio.CancelledError:
            raise reacao from None

    monkeypatch.setattr(worker, "PRAZO_DO_FLUXO", 3.0)
    falsas = PortasFalsas(gravar=reagir)
    por(engine)

    processar_um(engine, falsas)

    assert ler(engine) == [("morta", "fluxo", "TimeoutError")]
    [falha] = listar(engine, tipo=TipoEvento.FALHOU)
    assert (falha.dados["passo"], falha.dados["grave"]) == ("fluxo", True)
    [morte] = listar(engine, tipo=TipoEvento.DEVOLVIDA_HUMANO)
    assert (morte.dados["motivo"], morte.dados["tentativa"]) == ("gravacao_incerta", 1)
    assert reprocessar(engine, falsas) is False
    assert len(falsas.notas) == 1


def test_passo_que_vence_na_gravacao_grava_um_so_alerta_grave(engine, monkeypatch):
    monkeypatch.setattr(worker, "fechar_gravacao", lambda *_: None)
    por(engine)

    processar_um(engine, PortasFalsas(gravar=TimeoutError()))

    assert ler(engine) == [("morta", "decisao", "TimeoutError")]
    falhas = [(e.dados["passo"], e.dados["grave"]) for e in listar(engine, tipo=TipoEvento.FALHOU)]
    assert falhas == [("decisao", True), ("decisao", False)]


def test_worker_morto_no_meio_da_gravacao_nao_volta_para_a_fila(engine):
    por(engine)
    item = reivindicar(engine, CAIXAS)
    assert abrir_gravacao(engine, item)
    assert not abrir_gravacao(engine, item)
    assert not soltar(engine, item)
    vencer(engine)

    [morta] = recuperar_vencidas(engine, "fluxo", "PosseVencida")

    assert (morta.id, worker.motivo_da_morte(morta)) == (item.id, "gravacao_incerta")
    assert ler(engine, "estado") == [("morta",)]


def test_gravacao_que_a_porta_disse_que_falhou_pode_repetir(engine):
    por(engine)
    falsas = PortasFalsas(gravar=[ErroModelo("x"), GRAVADA])
    processar_um(engine, falsas)
    assert ler(engine, "estado, gravando_em, nota_em") == [("pendente", None, None)]

    assert reprocessar(engine, falsas) is True
    assert ler(engine, "estado") == [("concluida",)]
    assert {g.mensagem_id for g in falsas.pedidos["gravar"]} == {900}


@pytest.mark.parametrize(("antes", "graves"), [(0, [True, False]), (3, [True])])
def test_nota_que_pode_ter_saido_morre_com_alerta_grave_e_nunca_repete(engine, antes, graves):
    por(engine)
    mudar(engine, f"UPDATE athena.fila SET tentativas = {antes}")
    falsas = PortasFalsas(gravar=GravacaoIncerta())

    processar_um(engine, falsas)

    assert ler(engine) == [("morta", "decisao", "GravacaoIncerta")]
    assert [e.dados["grave"] for e in listar(engine, tipo=TipoEvento.FALHOU)] == graves
    [morte] = listar(engine, tipo=TipoEvento.DEVOLVIDA_HUMANO)
    assert morte.dados["motivo"] == "gravacao_incerta"
    assert reprocessar(engine, falsas) is False
    assert len(falsas.notas) == 1


def test_quem_perdeu_a_posse_nao_chega_a_gravar(engine):
    async def perder(_):
        mudar(engine, "UPDATE athena.fila SET posse = gen_random_uuid()")
        return TEXTOS[0]

    por(engine)
    falsas = PortasFalsas(redigir=perder)

    processar_um(engine, falsas)

    assert falsas.notas == []
    assert ler(engine, "estado, gravando_em") == [("executando", None)]


def test_gravacao_sem_nota_nao_marca_o_item(engine):
    por(engine)

    processar_um(engine, PortasFalsas(gravar=SaidaGravacao(gravados=["atributos"])))

    assert ler(engine, "estado, gravando_em, nota_em") == [("concluida", None, None)]
