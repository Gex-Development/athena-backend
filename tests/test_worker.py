import asyncio
import contextlib
import logging
import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from athena import worker
from athena.agentes.ligacoes import Ligacoes
from athena.agentes.modelos import EntradaRecusada
from athena.eventos.medicao import gravar_medicao
from athena.eventos.registro import TipoEvento, listar
from athena.ferramentas.contratos import SaidaGravacao
from athena.fila import POSSE_SEGUNDOS, enfileirar, reclassificar, reivindicar
from athena.ia.openrouter import ErroModelo, ErroZDR
from athena.worker import Oficina, processar
from tests.fluxo_falso import TEXTO, entrada, mensagem
from tests.portas_falsas import PortasFalsas

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
precisa_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
CAIXAS = frozenset({62})


@pytest.fixture
def engine():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.fila, athena.eventos"))
    yield motor
    motor.dispose()


def por(engine, mensagem_id=900, conversa=77):
    with engine.begin() as conexao:
        return enfileirar(conexao, mensagem_id=mensagem_id, conversa_id=conversa, caixa_id=62)


def da_fila(item, **campos):
    base = {
        "fila_id": item.id,
        "tentativa": item.tentativas,
        "mensagem_id": item.mensagem_id,
        "mensagem": mensagem(conversa=item.conversa_id),
        "caixa_id": item.caixa_id,
    }
    return entrada(**base | campos)


def oficina(engine, falsas=None, carregar=None, caixas=CAIXAS):
    async def padrao(item):
        return da_fila(item)

    ligacoes = Ligacoes((falsas or PortasFalsas()).portas, carregar or padrao, "v3.4")
    return Oficina(engine, caixas, ligacoes)


def processar_um(engine, *args, **campos):
    asyncio.run(processar(oficina(engine, *args, **campos), reivindicar(engine, CAIXAS)))


def ler(engine, colunas="estado, falha_passo, falha_erro"):
    with engine.connect() as conexao:
        return [
            tuple(x)
            for x in conexao.execute(text(f"SELECT {colunas} FROM athena.fila ORDER BY id"))
        ]


def tipos(engine, **filtro):
    return [e.tipo.value for e in reversed(listar(engine, **filtro))]


def test_a_posse_dura_mais_que_o_item():
    assert worker.PRAZO_DA_CARGA + worker.PRAZO_DO_FLUXO < POSSE_SEGUNDOS


@precisa_banco
def test_item_que_termina_e_concluido_com_um_evento_por_passo(engine):
    por(engine)

    processar_um(engine)

    assert ler(engine) == [("concluida", None, None)]
    assert tipos(engine).count("passo") == 6
    assert tipos(engine)[-1] == "sugerida"
    assert len(tipos(engine)) == 9


@precisa_banco
@pytest.mark.parametrize(("erro", "grave"), [(ErroModelo, False), (ErroZDR, True)])
def test_falha_de_passo_volta_para_a_fila_com_um_so_evento(engine, caplog, erro, grave):
    por(engine)

    processar_um(engine, PortasFalsas(redigir=erro(TEXTO)))

    assert ler(engine) == [("pendente", "redacao", erro.__name__)]
    [falha] = listar(engine, tipo=TipoEvento.FALHOU)
    assert falha.dados["grave"] is grave
    assert "devolvida_humano" not in tipos(engine)
    assert TEXTO not in caplog.text


@precisa_banco
def test_quarta_falha_morre_com_alerta_grave_e_vai_para_humano(engine):
    por(engine)
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET tentativas = 3"))

    processar_um(engine, PortasFalsas(redigir=ErroModelo("x")))

    assert ler(engine) == [("morta", "redacao", "ErroModelo")]
    [morte] = listar(engine, tipo=TipoEvento.DEVOLVIDA_HUMANO)
    assert (morte.dados["motivo"], morte.dados["tentativa"]) == ("tentativas", 4)
    [falha] = listar(engine, tipo=TipoEvento.FALHOU)
    assert (falha.dados["passo"], falha.dados["grave"]) == ("redacao", True)


@precisa_banco
def test_evento_do_passo_que_se_perdeu_e_refeito_na_devolucao(engine, monkeypatch):
    def perder(motor, medicao):
        return None if medicao.falha else gravar_medicao(motor, medicao)

    monkeypatch.setattr(worker, "gravar_medicao", perder)
    por(engine)

    processar_um(engine, PortasFalsas(redigir=ErroModelo("x")))

    [falha] = listar(engine, tipo=TipoEvento.FALHOU)
    assert (falha.dados["passo"], falha.dados["erro"]) == ("redacao", "ErroModelo")


@precisa_banco
@pytest.mark.parametrize(
    ("troca", "caixas"),
    [
        ({"caixa_id": 63}, {62, 63}),
        ({"mensagem_id": 901}, CAIXAS),
        ({"fila_id": 999999}, CAIXAS),
        ({"mensagem": mensagem(conversa=78)}, CAIXAS),
        ({}, {63}),
    ],
)
def test_conversa_de_outro_item_ou_de_caixa_fora_morre_sem_tocar_em_porta(engine, troca, caixas):
    async def carregar(item):
        return da_fila(item, **troca)

    por(engine)
    falsas = PortasFalsas()

    processar_um(engine, falsas, carregar, frozenset(caixas))

    assert ler(engine) == [("morta", "entrada", "EntradaRecusada")]
    assert not any(falsas.pedidos.values())
    assert tipos(engine) == ["falhou", "devolvida_humano"]
    morte, falha = listar(engine)
    assert (morte.dados["motivo"], falha.dados["grave"]) == ("entrada_recusada", True)
    assert (falha.dados["passo"], falha.dados["erro"]) == ("entrada", "EntradaRecusada")


@precisa_banco
@pytest.mark.parametrize(
    ("falha", "estado"),
    [
        (ErroModelo(TEXTO), "pendente"),
        (EntradaRecusada(TEXTO), "morta"),
        (asyncio.CancelledError(TEXTO), "pendente"),
    ],
)
def test_carga_que_falha_volta_e_a_recusada_morre(engine, falha, estado, caplog):
    async def carregar(_):
        raise falha

    por(engine)
    with caplog.at_level(logging.DEBUG):
        processar_um(engine, carregar=carregar)

    assert ler(engine) == [(estado, "entrada", type(falha).__name__)]
    [evento] = listar(engine, tipo=TipoEvento.FALHOU)
    assert (evento.dados["passo"], evento.dados["grave"]) == ("entrada", estado == "morta")
    assert TEXTO not in caplog.text


@precisa_banco
def test_carga_que_passa_do_prazo_volta_para_a_fila(engine, monkeypatch):
    async def demorar(item):
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(5)
        return da_fila(item)

    monkeypatch.setattr(worker, "PRAZO_DA_CARGA", 0.2)
    por(engine)

    processar_um(engine, carregar=demorar)

    assert ler(engine) == [("pendente", "entrada", "TimeoutError")]


@precisa_banco
def test_fluxo_que_passa_do_prazo_volta_para_a_fila_com_o_custo(engine, monkeypatch):
    async def demorar(_):
        await asyncio.sleep(60)

    monkeypatch.setattr(worker, "PRAZO_DO_FLUXO", 3.0)
    por(engine)

    processar_um(engine, PortasFalsas(classificar=demorar))

    assert ler(engine) == [("pendente", "fluxo", "TimeoutError")]
    [falha] = listar(engine, tipo=TipoEvento.FALHOU)
    assert (falha.dados["passo"], falha.dados["grave"]) == ("fluxo", False)
    [parado] = [e for e in listar(engine) if e.dados.get("interrompido")]
    assert (parado.dados["passo"], parado.dados["custoUsd"]) == ("classificacao", 0.01)
    assert (parado.tipo, parado.duracaoMs, parado.dados["contato"]) == ("passo", None, 12)


@precisa_banco
def test_contato_no_teto_conclui_o_item_sem_nota(engine):
    por(engine)
    falsas = PortasFalsas(teto_estourou=True)

    processar_um(engine, falsas)

    assert ler(engine) == [("concluida", None, None)]
    [evento] = listar(engine)
    assert (evento.tipo, evento.dados["motivo"]) == ("devolvida_humano", "teto_custo")
    assert falsas.notas == []


@precisa_banco
@pytest.mark.parametrize("falha", [None, ErroModelo("x")])
def test_quem_perdeu_a_posse_nao_muda_o_item_de_outro(engine, falha, caplog):
    async def perder(_):
        with engine.begin() as conexao:
            conexao.execute(text("UPDATE athena.fila SET posse = gen_random_uuid()"))
        if falha:
            raise falha
        return PortasFalsas().respostas["gravar"]

    por(engine)

    processar_um(engine, PortasFalsas(gravar=perder))

    assert ler(engine) == [("executando", None, None)]
    assert "devolvida_humano" not in tipos(engine)
    assert ("depois de perder a posse" in caplog.text) == (falha is None)


@precisa_banco
@pytest.mark.parametrize("reacao", [asyncio.CancelledError, ValueError])
def test_parada_no_meio_sobe_e_deixa_o_item_com_a_posse(engine, reacao):
    async def parar_no_meio():
        chegou = asyncio.Event()

        async def prender(_):
            chegou.set()
            try:
                await asyncio.sleep(60)
            finally:
                raise reacao

        item = reivindicar(engine, CAIXAS)
        tarefa = asyncio.create_task(processar(oficina(engine, carregar=prender), item))
        await chegou.wait()
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    por(engine)
    asyncio.run(parar_no_meio())

    assert ler(engine) == [("executando", None, None)]
    assert tipos(engine) == []


@precisa_banco
@pytest.mark.parametrize("gravados", [["nota_privada"], []])
def test_conversa_ja_classificada_so_roda_de_novo_com_pedido_de_reclassificacao(engine, gravados):
    async def nunca(_):
        raise AssertionError

    por(engine)
    processar_um(engine, PortasFalsas(gravar=SaidaGravacao(gravados=gravados)))
    por(engine, 901)
    falsas = PortasFalsas()

    processar_um(engine, falsas, nunca)

    assert ler(engine) == [("concluida", None, None)] * 2
    assert not any(falsas.pedidos.values())
    barrada = listar(engine)[0]
    assert (barrada.tipo, barrada.dados["motivo"]) == ("barrada_flood", "ja_classificada")
    assert (barrada.dados["passo"], tipos(engine).count("classificada")) == ("guarda", 1)

    with engine.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.chatwoot_gravacoes"))
        assert reclassificar(conexao, conversa_id=77, caixa_id=62, time=2)
    assert ler(engine, "mensagem_id, estado") == [(900, "concluida"), (901, "pendente")]
    processar_um(engine, falsas)

    assert ler(engine) == [("concluida", None, None)] * 2
    assert tipos(engine).count("classificada") == 2
    assert len(falsas.notas) == 1


@precisa_banco
def test_mensagem_que_agrupa_a_que_falhou_depois_de_classificar_roda_o_fluxo(engine):
    por(engine)
    processar_um(engine, PortasFalsas(redigir=ErroModelo("x")))
    por(engine, 901)
    madura = "disponivel_em = now(), criado_em = now() - interval '11 seconds'"
    with engine.begin() as conexao:
        conexao.execute(text(f"UPDATE athena.fila SET {madura}"))
    falsas = PortasFalsas()

    asyncio.run(processar(oficina(engine, falsas), reivindicar(engine, CAIXAS, 10)))

    assert ler(engine, "mensagem_id, estado") == [(900, "concluida"), (901, "concluida")]
    assert tipos(engine).count("classificada") == 2
    assert len(falsas.notas) == 1
