import asyncio
import threading
import time

import pytest
from sqlalchemy import create_engine

from athena import worker
from athena.eventos.registro import listar
from athena.ia.openrouter import ErroModelo
from athena.worker import trabalhar
from tests.portas_falsas import PortasFalsas
from tests.test_fila_falhas import mudar
from tests.test_worker import da_fila, engine, ler, oficina, por, precisa_banco, tipos

__all__ = ["engine"]


async def ate(condicao, parar):
    async with asyncio.timeout(15):
        while not condicao():
            await asyncio.sleep(0.02)
    parar.set()


def trabalhar_ate(alvo, condicao):
    async def rodar():
        parar = asyncio.Event()
        await asyncio.gather(trabalhar(alvo, parar), ate(condicao, parar))

    asyncio.run(rodar())


def vencer_na_quarta(engine):
    mudar(
        engine,
        "UPDATE athena.fila SET estado = 'executando', tentativas = 4, "
        "posse = gen_random_uuid(), posse_ate = now() - interval '1 second'",
    )


@precisa_banco
def test_item_que_falha_nao_derruba_os_outros_nem_o_laco(engine):
    async def carregar(item):
        if item.conversa_id == 77:
            raise ErroModelo("x")
        return da_fila(item)

    por(engine)
    por(engine, 901, conversa=78)
    por(engine, 902, conversa=79)

    trabalhar_ate(
        oficina(engine, carregar=carregar),
        lambda: ler(engine, "estado") == [("pendente",), ("concluida",), ("concluida",)],
    )


@precisa_banco
def test_porta_que_se_cancela_sozinha_nao_derruba_as_vagas(engine):
    async def redigir(pedido):
        if pedido.entrada.mensagem.conversa_id == 77:
            raise asyncio.CancelledError
        return PortasFalsas().respostas["redigir"]

    por(engine)
    por(engine, 950, conversa=78)

    trabalhar_ate(
        oficina(engine, PortasFalsas(redigir=redigir)),
        lambda: ler(engine, "estado") == [("pendente",), ("concluida",)],
    )
    assert ler(engine)[0] == ("pendente", "redacao", "CancelledError")


def test_laco_que_termina_sozinho_encerra_o_worker_com_erro(monkeypatch):
    async def morrer(*_):
        raise asyncio.CancelledError

    monkeypatch.setattr(worker, "vaga", morrer)
    monkeypatch.setattr(worker, "recuperar", lambda _, parar: parar.wait())

    with pytest.raises(RuntimeError, match="sem pedido de parada"):
        asyncio.run(trabalhar(oficina(None), asyncio.Event()))


@precisa_banco
def test_parada_espera_o_item_em_andamento_terminar(engine):
    async def rodar():
        comecou, parar = asyncio.Event(), asyncio.Event()

        async def redigir(_):
            comecou.set()
            await asyncio.sleep(0.3)
            return PortasFalsas().respostas["redigir"]

        laco = asyncio.create_task(trabalhar(oficina(engine, PortasFalsas(redigir=redigir)), parar))
        await asyncio.wait_for(comecou.wait(), 15)
        parar.set()
        await laco

    por(engine)
    por(engine, 901)

    asyncio.run(rodar())

    assert ler(engine, "estado, tentativas") == [("concluida", 1), ("pendente", 0)]


async def prender(_):
    await asyncio.sleep(60)


RAMO_FALHO = {"buscar_pedido": ErroModelo("x"), "classificar": prender}


@precisa_banco
@pytest.mark.parametrize(
    ("trocas", "antes", "ficou"),
    [
        ({"redigir": prender}, 0, ("pendente", 0, None)),
        (RAMO_FALHO, 0, ("pendente", 1, "pedido")),
        (RAMO_FALHO, 3, ("morta", 4, "pedido")),
    ],
)
def test_parada_solta_o_que_nao_falhou_e_devolve_o_que_falhou(
    engine, monkeypatch, trocas, antes, ficou
):
    monkeypatch.setattr(worker, "ESPERA_DA_PARADA", 0.1)
    falsas = PortasFalsas(**trocas)
    por(engine)
    mudar(engine, f"UPDATE athena.fila SET tentativas = {antes}")

    alvo = oficina(engine, falsas)
    trabalhar_ate(alvo, lambda: falsas.pedidos["redigir"] or "falhou" in tipos(engine))

    assert ler(engine, "estado, tentativas, falha_passo") == [ficou]
    assert tipos(engine).count("falhou") == (trocas is RAMO_FALHO)
    assert tipos(engine).count("devolvida_humano") == (antes == 3)


@precisa_banco
@pytest.mark.parametrize("escrita", ["devolver", "concluir", "recuperar_vencidas"])
def test_parada_espera_o_desfecho_ja_decidido(engine, monkeypatch, escrita):
    def demorar(*args, **campos):
        comecou.set()
        time.sleep(0.6)
        return original(*args, **campos)

    async def carregar(item):
        return da_fila(item, caixa_id=63 if escrita == "devolver" else 62)

    async def rodar():
        parar = asyncio.Event()
        alvo = oficina(engine, PortasFalsas(teto_estourou=True), carregar)
        await asyncio.gather(trabalhar(alvo, parar), ate(comecou.is_set, parar))

    original, comecou = getattr(worker, escrita), threading.Event()
    monkeypatch.setattr(worker, "ESPERA_DA_PARADA", 0.1)
    monkeypatch.setattr(worker, escrita, demorar)
    por(engine)
    if escrita == "recuperar_vencidas":
        vencer_na_quarta(engine)

    asyncio.run(rodar())

    assert ler(engine, "estado") == [("concluida" if escrita == "concluir" else "morta",)]
    assert tipos(engine)[-1] == "devolvida_humano"


@precisa_banco
def test_soltar_que_falha_na_parada_nao_engole_a_parada(engine, monkeypatch, caplog):
    def falhar(*_):
        raise RuntimeError("texto-do-erro")

    async def rodar():
        comecou = asyncio.Event()

        async def prender(_):
            comecou.set()
            await asyncio.sleep(60)

        alvo = oficina(engine, PortasFalsas(redigir=prender))
        laco = asyncio.create_task(worker.vaga(alvo, asyncio.Event()))
        await asyncio.wait_for(comecou.wait(), 15)
        laco.cancel()
        async with asyncio.timeout(10):
            await asyncio.wait([laco])
        assert laco.cancelled()

    monkeypatch.setattr(worker, "soltar", falhar)
    por(engine)

    asyncio.run(rodar())

    assert ler(engine, "estado, tentativas") == [("executando", 1)]
    assert "não foi solto (RuntimeError)" in caplog.text
    assert "texto-do-erro" not in caplog.text


@precisa_banco
def test_item_pego_durante_a_parada_volta_sem_rodar(engine):
    async def rodar():
        parar = asyncio.Event()
        parar.set()
        return await worker.pegar(oficina(engine, falsas), parar)

    por(engine)
    falsas = PortasFalsas()

    assert asyncio.run(rodar()) is False
    assert ler(engine, "estado, tentativas") == [("pendente", 0)]
    assert falsas.notas == []


@precisa_banco
def test_posse_vencida_na_quarta_vez_vira_morta_com_alerta(engine):
    por(engine)
    vencer_na_quarta(engine)

    trabalhar_ate(oficina(engine), lambda: "devolvida_humano" in tipos(engine))

    assert ler(engine) == [("morta", "fluxo", "PosseVencida")]
    assert tipos(engine) == ["falhou", "devolvida_humano"]
    assert [e.dados.get("motivo") for e in listar(engine)] == ["tentativas", None]


def test_banco_fora_do_ar_nao_derruba_o_laco(monkeypatch, caplog):
    monkeypatch.setattr(worker, "FORA_DO_AR", 0.01)
    motor = create_engine(
        "postgresql+psycopg://u:senha-inventada@127.0.0.1:1/nada",
        connect_args={"connect_timeout": 1},
    )

    trabalhar_ate(
        oficina(motor), lambda: caplog.text.count("Fila fora do ar (OperationalError)") > 2
    )

    motor.dispose()
    assert "Posses vencidas não recuperadas (OperationalError)" in caplog.text
    assert "senha-inventada" not in caplog.text
