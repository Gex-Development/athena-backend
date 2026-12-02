import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from athena.config.painel import ConfiguracaoInvalida, gravar_configuracao
from athena.config.settings import Settings
from athena.eventos import custo
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento, registrar
from athena.ia.openrouter import ErroFormato, ErroModelo, ErroSemSaldo, consumo_do_dia
from tests import test_eventos

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
CHAVE = "chave-inventada"
CONFIG = SimpleNamespace(teto_contato_usd=Decimal("0.50"), openrouter_api_key=CHAVE)


@pytest.fixture(autouse=True)
def dia(monkeypatch):
    inicio = custo.inicio_do_dia_utc()
    monkeypatch.setattr(custo, "inicio_do_dia_utc", lambda: inicio)
    return inicio


def gastar(engine, *valores, contato=12):
    medicao = Medicao(passo=Passo.CHAT, versao_catalogo="v1", conversa_id=1, contato_id=contato)
    for valor in valores:
        medicao.somar_ia(valor, "typesafe/jev")
    gravar_medicao(engine, medicao)


@precisa_banco
def test_chave_com_espaco_ou_quebra_de_linha_no_fim_vai_limpa_para_a_consulta(banco):
    vistas = []
    for chave in (f" {CHAVE}\n", " ", None):
        config = SimpleNamespace(openrouter_api_key=chave)
        custo.conferir_fatura(banco, config, lambda lida: vistas.append(lida) or 0.0)

    assert vistas == [CHAVE, None, None]


def test_teto_padrao_e_meio_dolar_e_aceita_qualquer_valor_positivo(monkeypatch):
    base = {"database_url": "postgresql://u:s@h/db"}
    monkeypatch.delenv("ATHENA_TETO_CONTATO_USD", raising=False)

    assert Settings(**base, _env_file=None).teto_contato_usd == Decimal("0.50")
    monkeypatch.setenv("ATHENA_TETO_CONTATO_USD", "0.05")
    assert Settings(**base).teto_contato_usd == Decimal("0.05")


@pytest.mark.parametrize("teto", ["0", "-1", "NaN", "Infinity", "meio"])
def test_teto_sem_valor_util_e_recusado(teto):
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql://u:s@h/db", teto_contato_usd=teto)


@precisa_banco
def test_teto_estoura_ao_alcancar_o_valor_so_para_aquele_contato(engine):
    gastar(engine, 0.4)
    gastar(engine, 9, contato=1)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, 0.1)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize("valor", [None, float("nan"), -1.0])
def test_chamada_sem_custo_conta_pelo_estimado_e_o_teto_fecha(engine, valor):
    gastar(engine, *[valor] * 30)
    gastar(engine, *[valor] * 9, 0.1)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, valor)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_gasto_de_passo_que_falhou_ou_sem_conversa_conta_no_teto(engine):
    medicao = Medicao(passo=Passo.CHAT, versao_catalogo="v1", conversa_id=None, contato_id=12)
    with pytest.raises(KeyError), medicao:
        medicao.somar_ia(0.5, "typesafe/jev")
        raise KeyError
    gravar_medicao(engine, medicao)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_custo_gravado_sem_contato_nao_conta_para_ninguem(engine):
    gastar(engine, 9, contato=None)

    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
def test_dez_chamadas_de_cinco_centavos_alcancam_meio_dolar(engine):
    gastar(engine, *[0.05] * 10)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize("ruim", ["caro", None, True, -9, [5], {}])
def test_custo_gravado_ilegivel_conta_como_chamada_sem_custo(engine, ruim):
    registrar(engine, 1, TipoEvento.PASSO, dados={"custoUsd": ruim, "contato": 12})
    registrar(engine, 1, TipoEvento.PASSO, dados={"semCusto": "x", "contato": 12})
    gastar(engine, 0.48)
    assert not custo.teto_do_contato_estourou(engine, CONFIG, 12)

    gastar(engine, 0.01)

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12)


@precisa_banco
@pytest.mark.parametrize(("segundos", "estourou"), [(-1, False), (0, True)])
def test_gasto_do_dia_comeca_a_meia_noite(engine, dia, segundos, estourou):
    gastar(engine, 9)
    with engine.begin() as conexao:
        conexao.execute(
            text("UPDATE athena.eventos SET em_utc = :em"),
            {"em": dia + timedelta(seconds=segundos)},
        )

    assert custo.teto_do_contato_estourou(engine, CONFIG, 12) is estourou


@pytest.fixture
def banco(engine):
    limpar = text("DELETE FROM athena.configuracao WHERE chave = :c")
    with engine.begin() as conexao:
        conexao.execute(limpar, {"c": custo.CHAVE_FATURA})
    yield engine
    with engine.begin() as conexao:
        conexao.execute(limpar, {"c": custo.CHAVE_FATURA})


@precisa_banco
@pytest.mark.parametrize(
    ("gasto", "cobrado", "bate"),
    [
        (2.0, 2.0, True),
        (2.0, 2.1, True),
        (2.0, 2.105, True),
        (1.9, 2.0, True),
        (1.899999999, 2.0, False),
        (2.0, 2.12, False),
        (2.0, 2.2, False),
        (2.0, 1.95, True),
        (0.5, 0.55, True),
        (2.0, 1.8, False),
        (2.0, 0.0, False),
        (0.04, 0.0, True),
        (0.0, 0.06, False),
    ],
)
def test_conferencia_compara_o_dia_com_tolerancia(banco, dia, gasto, cobrado, bate):
    gastar(banco, gasto / 2)
    gastar(banco, None, contato=None)
    for custo_usd in (gasto / 2, None):
        registrar(banco, None, TipoEvento.FALHOU, dados={"custoUsd": custo_usd})
    chaves = []

    custo.conferir_fatura(banco, CONFIG, lambda chave: chaves.append(chave) or cobrado)

    ((conferido, conferida),) = custo.listar_conferencias(banco).items()
    assert (conferido, chaves) == (dia.date(), [CHAVE])
    assert (conferida.registradoUsd, conferida.chamadasSemCusto) == (gasto, 2)
    assert (conferida.openrouterUsd, conferida.bate) == (cobrado, bate)


@precisa_banco
@pytest.mark.parametrize(("segundos", "somado"), [(-1, 0), (0, 9), (86_399, 9), (86_400, 0)])
def test_conferencia_so_soma_o_dia_utc(banco, dia, segundos, somado):
    gastar(banco, 9)
    with banco.begin() as conexao:
        conexao.execute(
            text("UPDATE athena.eventos SET em_utc = :em"),
            {"em": dia + timedelta(seconds=segundos)},
        )

    custo.conferir_fatura(banco, CONFIG, lambda _: 0.0)

    assert custo.listar_conferencias(banco)[dia.date()].registradoUsd == somado


@precisa_banco
def test_consulta_que_falha_guarda_a_ultima_conferencia(banco, dia, caplog):
    def falhar(_):
        raise ErroSemSaldo(CHAVE)

    custo.conferir_fatura(banco, CONFIG, lambda _: 0.01)
    custo.conferir_fatura(banco, CONFIG, falhar)

    assert custo.listar_conferencias(banco)[dia.date()].openrouterUsd == 0.01
    assert caplog.messages == ["Fatura do dia não conferida (ErroSemSaldo)"]


@precisa_banco
def test_consulta_que_atravessa_a_meia_noite_nao_muda_nada(banco, dia, monkeypatch):
    custo.conferir_fatura(banco, CONFIG, lambda _: 0.01)

    def virar(_):
        monkeypatch.setattr(custo, "inicio_do_dia_utc", lambda: dia + timedelta(days=1))
        return 9.0

    custo.conferir_fatura(banco, CONFIG, virar)

    ((conferido, conferida),) = custo.listar_conferencias(banco).items()
    assert (conferido, conferida.openrouterUsd) == (dia.date(), 0.01)


@precisa_banco
def test_consulta_que_demora_nao_troca_a_mais_nova_de_outra_replica(banco, dia):
    def demorar(_):
        custo.conferir_fatura(banco, CONFIG, lambda _: 0.02)
        return 9.0

    custo.conferir_fatura(banco, CONFIG, demorar)

    assert custo.listar_conferencias(banco)[dia.date()].openrouterUsd == 0.02


@precisa_banco
def test_gravacao_espera_a_vez_e_guarda_o_que_outra_replica_gravou(banco, dia):
    ontem = dia.date() - timedelta(days=1)
    custo.conferir_fatura(banco, CONFIG, lambda _: 0.0)
    da_outra = custo.Conferencias(dias={ontem: custo.listar_conferencias(banco)[dia.date()]})
    with ThreadPoolExecutor() as fios:
        with banco.begin() as dona:
            dona.execute(custo.TRAVAR, {"trava": custo.CHAVE_FATURA})
            espera = fios.submit(custo.conferir_fatura, banco, CONFIG, lambda _: 0.0)
            with pytest.raises(TimeoutError):
                espera.result(0.5)
            gravar_configuracao(banco, custo.CHAVE_FATURA, da_outra, "rotina")
        espera.result(5)

    assert list(custo.listar_conferencias(banco)) == [ontem, dia.date()]


@precisa_banco
def test_trava_presa_alem_do_prazo_desiste_sem_gravar(banco, monkeypatch):
    monkeypatch.setattr(custo, "PRAZO_DA_TRAVA", "1s")
    with ThreadPoolExecutor() as fios, banco.begin() as dona:
        dona.execute(custo.TRAVAR, {"trava": custo.CHAVE_FATURA})
        espera = fios.submit(custo.conferir_fatura, banco, CONFIG, lambda _: 0.0)
        with pytest.raises(OperationalError, match="lock timeout"):
            espera.result(5)

    assert custo.listar_conferencias(banco) == {}


@precisa_banco
def test_conferencia_le_e_grava_pela_conexao_que_segura_a_trava(banco, dia):
    sozinha = create_engine(banco.url, pool_size=1, max_overflow=0, pool_timeout=1)
    custo.conferir_fatura(sozinha, CONFIG, lambda _: 0.0)
    sozinha.dispose()

    assert list(custo.listar_conferencias(banco)) == [dia.date()]


@precisa_banco
def test_conferencia_guarda_92_dias_e_lista_o_periodo_em_ordem(banco, dia):
    hoje = dia.date()
    custo.conferir_fatura(banco, CONFIG, lambda _: 0.0)
    modelo = custo.listar_conferencias(banco)[hoje]
    antigas = {hoje - timedelta(days=n): modelo for n in range(1, 101)}
    guardar = custo.Conferencias(dias=antigas)
    gravar_configuracao(banco, custo.CHAVE_FATURA, guardar, "rotina")

    custo.conferir_fatura(banco, CONFIG, lambda _: 0.0)

    esperados = [hoje - timedelta(days=n) for n in range(91, -1, -1)]
    assert list(custo.listar_conferencias(banco)) == esperados
    assert list(custo.listar_conferencias(banco, esperados[-3], esperados[-2])) == esperados[-3:-1]


@precisa_banco
def test_conferencia_ilegivel_no_banco_vira_erro_e_nao_e_trocada(banco):
    estragar = text(
        "INSERT INTO athena.configuracao (chave, valor) VALUES (:c, jsonb_build_object('dias', 1))"
    )
    with banco.begin() as conexao:
        conexao.execute(estragar, {"c": custo.CHAVE_FATURA})

    for _ in range(2):
        with pytest.raises(ConfiguracaoInvalida):
            custo.conferir_fatura(banco, CONFIG, lambda _: 0.0)


def consultar(resposta):
    pedidos = []

    def responder(pedido):
        pedidos.append(pedido)
        assert str(pedido.url) == "https://openrouter.ai/api/v1/key"
        assert pedido.headers["Authorization"] == f"Bearer {CHAVE}"
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    transporte = httpx.MockTransport(responder)
    with httpx.Client(transport=transporte, follow_redirects=True) as cliente:
        try:
            return consumo_do_dia(CHAVE, cliente=cliente)
        finally:
            assert len(pedidos) == 1


@pytest.mark.parametrize("valor", [0, 1.25])
def test_consumo_do_dia_le_o_campo_da_chave(valor):
    assert consultar(httpx.Response(200, json={"data": {"usage_daily": valor}})) == valor


@pytest.mark.parametrize("valor", ["nan", "1.25", True, False, -1, None, [1], 10**400])
def test_consumo_que_nao_e_numero_util_vira_erro(valor):
    with pytest.raises(ErroFormato, match="não informou o consumo do dia"):
        consultar(httpx.Response(200, json={"data": {"usage_daily": valor}}))


@pytest.mark.parametrize(
    ("resposta", "erro"),
    [
        (httpx.Response(200, json={"data": {"usage": 1}}), ErroFormato),
        (httpx.Response(200, json=[CHAVE]), ErroFormato),
        (httpx.Response(200, text=CHAVE), ErroFormato),
        (httpx.Response(200, content=b"[" * 300_000), ErroFormato),
        (httpx.Response(200, content=b'{"data": {"usage_daily": Infinity}}'), ErroFormato),
        (httpx.Response(200, content=b'{"data": {"usage_daily": NaN}}'), ErroFormato),
        (httpx.Response(302, headers={"location": f"https://x/{CHAVE}"}), ErroFormato),
        (httpx.Response(304, json={"data": {"usage_daily": 3}}), ErroFormato),
        (httpx.Response(401, text=CHAVE), ErroModelo),
        (httpx.Response(402, text=CHAVE), ErroSemSaldo),
        (httpx.ConnectTimeout(CHAVE), ErroModelo),
        (httpx.DecodingError(CHAVE), ErroModelo),
    ],
)
def test_consumo_que_falha_vira_erro_sem_a_chave(resposta, erro, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(erro) as falha:
        consultar(resposta)

    assert type(falha.value) is erro
    assert falha.value.__suppress_context__ or falha.value.__context__ is None
    assert CHAVE not in str(falha.value) + caplog.text


@pytest.mark.parametrize(
    ("chave", "motivo"),
    [(None, "falta a chave"), ("", "falta a chave"), ("segredo-ç", "caractere inválido")],
)
def test_chave_ausente_ou_invalida_nao_chama_a_rede(monkeypatch, chave, motivo):
    monkeypatch.setattr(httpx, "Client", None)

    with pytest.raises(ErroModelo, match=motivo) as falha:
        consumo_do_dia(chave)

    assert "segredo" not in repr(falha.value) and falha.value.__context__ is None
