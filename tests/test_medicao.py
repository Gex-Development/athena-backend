import asyncio
import logging
from decimal import Decimal

import pytest
from sqlalchemy import create_engine

from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento, listar
from athena.ia.openrouter import ErroModelo, ErroSemSaldo, ErroZDR
from tests import test_eventos

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
TEXTO = "frase-inventada-do-cliente"
RUIM = f"{TEXTO} x"
MEDIDO = {"passo": "classificacao", "chamadasIa": 1, "custoUsd": 0.1}
RECUSADO = MEDIDO | {"dadosRecusados": True}
FORJADOS = "passo contato chamadasIa custoUsd semCusto modelo dadosRecusados"
DERIVADO = ErroModelo(TEXTO)
DERIVADO.__cause__ = DERIVADO.__context__ = ErroZDR()


def nova(**campos) -> Medicao:
    base = {"passo": Passo.CLASSIFICACAO, "versao_catalogo": "v3.4", "conversa_id": 77}
    return Medicao(**base | campos)


@pytest.mark.parametrize(
    "custo",
    [None, float("nan"), -1.0, float("inf"), 10_000, 10**400, True, "caro", Decimal("sNaN"), {}],
)
def test_custo_soma_e_desconhecido_nao_vira_zero(custo):
    medicao = nova()
    medicao.somar_ia(custo, "typesafe/velho")
    assert medicao.base() == {"passo": "classificacao", "chamadasIa": 1, "semCusto": 1}
    for conhecido, modelo in ((0.0002, "typesafe/jev"), (Decimal("0.0003"), " "), (9999, "")):
        medicao.somar_ia(conhecido, modelo)
    assert medicao.custo_usd == pytest.approx(9999.0005, abs=1e-9)
    assert (medicao.chamadas_ia, medicao.sem_custo, medicao.modelo) == (4, 1, "typesafe/jev")
    assert "typesafe" not in repr(medicao)


def test_dados_nao_trocam_o_medido_e_custo_zero_informado_fica_zero():
    medicao = nova(dados=dict.fromkeys(FORJADOS.split(), 0) | {"motivo": "rastreio"})
    assert "rastreio" not in repr(medicao)
    assert medicao.completo() == {"passo": "classificacao", "motivo": "rastreio"}
    medicao.somar_ia(0.0, {"nome": TEXTO})
    assert medicao.completo() == MEDIDO | {"custoUsd": 0.0, "motivo": "rastreio"}


@pytest.mark.parametrize(
    ("falha", "grave"),
    [
        (DERIVADO, False),
        (ErroZDR(TEXTO), True),
        (asyncio.CancelledError(TEXTO), False),
        (ExceptionGroup(TEXTO, [ValueError(), ExceptionGroup("g", [ErroSemSaldo()])]), True),
        (ExceptionGroup(TEXTO, [ValueError()]), False),
    ],
)
def test_falha_vira_falhou_sem_mensagem_mantem_o_custo_e_sobe(falha, grave):
    medicao = nova(dados={"motivo": "rastreio"})
    with pytest.raises(type(falha)) as subiu, medicao:
        medicao.somar_ia(0.1, None)
        raise falha
    assert subiu.value is falha
    assert medicao.tipo == TipoEvento.FALHOU
    assert medicao.completo() == MEDIDO | {"erro": type(falha).__name__, "grave": grave}
    assert TEXTO not in repr(medicao)


def test_prazo_dentro_da_medicao_vira_falha_e_a_medicao_nao_se_repete():
    async def rodar(medicao):
        with medicao:
            async with asyncio.timeout(0.05):
                await asyncio.sleep(5)

    medicao = nova()
    assert medicao.duracao_ms is None
    with pytest.raises(TimeoutError):
        asyncio.run(rodar(medicao))
    assert medicao.falha["erro"] == "TimeoutError" and 10 <= medicao.duracao_ms < 4000
    with pytest.raises(RuntimeError, match="um passo só"), medicao:
        pass


def test_banco_fora_nao_derruba_e_nao_vaza(caplog):
    motor = create_engine("postgresql+psycopg://u:senha-inventada@127.0.0.1:1/x?connect_timeout=1")
    with caplog.at_level(logging.DEBUG, logger="athena"):
        assert gravar_medicao(motor, nova()) is None
    motor.dispose()
    assert "Evento do passo classificacao não gravado (OperationalError)" in caplog.text
    assert "senha-inventada" not in caplog.text


@precisa_banco
def test_passo_grava_um_evento_com_duracao_versao_custo_e_modelo(engine):
    with nova(contato_id=12, dados={"motivo": "rastreio"}) as medicao:
        medicao.somar_ia(0.1, "typesafe/jev-1.13-20260917")
        medicao.tipo = TipoEvento.CLASSIFICADA
        with pytest.raises(RuntimeError, match="aberta"):
            gravar_medicao(engine, medicao)
    assert gravar_medicao(engine, medicao) == gravar_medicao(engine, medicao) is not None
    with pytest.raises(RuntimeError, match="gravada"):
        medicao.somar_ia(5, None)
    [evento] = listar(engine)
    assert (evento.conversaId, evento.tipo, evento.versaoCatalogo) == (77, "classificada", "v3.4")
    assert evento.duracaoMs == medicao.duracao_ms is not None
    extras = {"modelo": "typesafe/jev-1.13-20260917", "motivo": "rastreio", "contato": 12}
    assert evento.dados == MEDIDO | extras


@precisa_banco
@pytest.mark.parametrize("dados", [{"textoCliente": TEXTO}, {"x": {1}}, None, {"motivo": RUIM}])
def test_dado_recusado_perde_so_os_extras(engine, caplog, dados):
    medicao = nova(dados=dados, contato_id=12, tipo=TipoEvento.SUGERIDA)
    medicao.somar_ia(0.1, "typesafe/jev")
    gravar_medicao(engine, medicao)
    [evento] = listar(engine)
    assert (evento.tipo, evento.versaoCatalogo) == ("sugerida", "v3.4")
    assert evento.dados == RECUSADO | {"contato": 12}
    with pytest.raises(RuntimeError, match="um passo só"):
        medicao.__enter__()
    assert TEXTO not in caplog.text


@precisa_banco
@pytest.mark.parametrize(
    "ruim", [{"versao_catalogo": RUIM}, {"contato_id": 13055550199}, {"conversa_id": None}]
)
def test_campo_recusado_vira_passo_sem_perder_o_custo(engine, caplog, ruim):
    medicao = nova(**{"contato_id": 12, "tipo": TipoEvento.SUGERIDA} | ruim)
    assert "13055550199" not in repr(medicao) and TEXTO not in repr(medicao)
    medicao.somar_ia(0.1, None)
    gravar_medicao(engine, medicao)
    [evento] = listar(engine)
    assert (evento.tipo, evento.versaoCatalogo, evento.dados) == ("passo", None, RECUSADO)
    assert TEXTO not in caplog.text


@precisa_banco
@pytest.mark.parametrize("ruim", [{}, {"versao_catalogo": RUIM}])
def test_falha_grave_com_campo_recusado_continua_grave(engine, ruim):
    with pytest.raises(ErroSemSaldo), nova(**ruim) as medicao:
        medicao.somar_ia(0.1, "01-ai/13055550199")
        raise ErroSemSaldo(TEXTO)
    gravar_medicao(engine, medicao)
    [evento] = listar(engine)
    assert (evento.tipo, evento.duracaoMs) == ("falhou", medicao.duracao_ms)
    assert evento.dados == RECUSADO | {"erro": "ErroSemSaldo", "grave": True}


@precisa_banco
def test_conversa_que_o_banco_nao_aceita_nao_derruba(engine, caplog):
    assert gravar_medicao(engine, nova(conversa_id=2**63)) is None
    assert "não gravado (DataError)" in caplog.text
