import pytest
from sqlalchemy import text

from athena.api.app import app
from athena.config import settings as modulo_settings
from athena.config.banco import get_engine
from athena.eventos import custo, medidas
from athena.ferramentas.contratos import Canal
from tests import test_alertas, test_eventos, test_papeis
from tests.test_contrato import carregar, validador
from tests.test_medidas import FIM, INICIO

banco_limpo, engine = test_alertas.banco_limpo, test_alertas.engine
visitante = test_papeis.cliente
precisa_banco = test_eventos.precisa_banco
ROTA = "/v1/agente/indicadores"
EVENTOS = """
    INSERT INTO athena.eventos (conversa_id, tipo, em_utc, duracao_ms, dados) VALUES
    (1, 'recebida', '2026-11-20T23:59:58Z', 40, '{"fila": 1, "caixa": 3}'),
    (1, 'passo', '2026-11-21T00:00:10Z', 9, '{"passo":"redacao","canal":"email","custoUsd": 0.2}'),
    (1, 'sugerida', '2026-11-21T00:00:10Z', NULL, '{"fila": 1}'),
    (1, 'falhou', '2026-11-21T00:00:11Z', NULL, '{"passo": "worker", "custoUsd": 0.05}'),
    (2, 'recebida', '2026-11-21T10:00Z', NULL, '{"fila": 2, "caixa": 3}'),
    (2, 'falhou', '2026-11-21T23:59:59Z', 5, '{"passo": "pedido", "custoUsd": 0.3}'),
    (1, 'passo', '2026-11-22T00:00Z', 5, '{"custoUsd": 9}')
"""
VOLUME = """INSERT INTO athena.eventos (conversa_id, tipo, em_utc, dados)
    SELECT n, t.tipo, '2026-11-20T12:00Z', CAST(t.dados AS jsonb) FROM generate_series(1, 40000) n,
    (VALUES ('recebida', '{}'), ('passo', '{"canal": "email"}')) t(tipo, dados)"""


@pytest.fixture
def cliente(visitante):
    app.dependency_overrides[get_engine] = lambda: None
    test_papeis.entrar(visitante, "chefe@gexcorp.com.br")
    yield visitante
    app.dependency_overrides.clear()


def test_canais_da_rota_sao_os_do_contrato():
    contrato = carregar("componentes.yaml")["components"]["schemas"]["Canal"]["enum"]
    assert list(Canal) == contrato


@pytest.mark.parametrize(
    "consulta",
    [
        "",
        "?de=2026-11-20",
        "?de=2026-11-20&ate=ontem",
        "?de=20261120&ate=20261120",
        "?de=2026-11-20T00:00:00-03:00&ate=2026-11-20",
        "?de=2026-11-21&ate=2026-11-20",
        "?de=2026-01-01&ate=2026-04-03",
        "?de=0001-01-01&ate=9999-12-31",
        "?de=9999-12-31&ate=9999-12-31",
        "?de=2026-11-20&ate=2026-11-20&canal=fax",
    ],
)
def test_periodo_ou_canal_invalido_devolve_422_no_formato(cliente, consulta):
    resposta = cliente.get(ROTA + consulta)

    assert resposta.status_code == 422
    assert resposta.json()["code"] == "invalid_request"
    assert set(resposta.json()) == {"error", "code"}


@precisa_banco
def test_indicadores_do_periodo_seguem_o_contrato(cliente, engine):
    app.dependency_overrides[get_engine] = lambda: engine
    with engine.begin() as conexao:
        conexao.execute(text(EVENTOS))
    tudo = cliente.get(f"{ROTA}?de=2026-11-20&ate=2026-11-21").json()
    email = cliente.get(f"{ROTA}?de=2026-11-20&ate=2026-11-21&canal=email").json()
    virada = cliente.get(f"{ROTA}?de=2026-11-20&ate=2026-11-20&canal=email").json()["totais"]
    depois = cliente.get(f"{ROTA}?de=2026-11-22&ate=2026-11-22&canal=email").json()
    validador("Indicadores").validate(tudo)
    assert tudo["periodo"] == {"de": "2026-11-20", "ate": "2026-11-21"}
    assert tudo["totais"]["custoIaUsd"] == pytest.approx(0.55)
    assert (tudo["totais"]["pctConfiancaAlta"], tudo["totais"]["conversasSemCanal"]) == (None, 1)
    assert [dia["dia"] for dia in tudo["porDia"]] == ["2026-11-20", "2026-11-21"]
    assert [p["passo"] for p in tudo["porPasso"]] == ["pedido", "recebida", "redacao", "worker"]
    assert [c["conversaId"] for c in tudo["conversasMaisCaras"]] == [2, 1]
    assert [p["passo"] for p in email["porPasso"]] == ["recebida", "redacao", "worker"]
    assert email["conversasMaisCaras"] == [{"conversaId": 1, "custoIaUsd": 0.25}]
    assert (email["totais"]["custoIaUsd"], email["totais"]["conversasSemCanal"]) == (0.25, 0)
    assert (virada["conversas"], virada["latenciaP95Seg"]) == (1, pytest.approx(12))
    assert virada["conversasSemCanal"] == 0
    assert [p["passo"] for p in depois["porPasso"]] == ["passo"]
    assert depois["conversasMaisCaras"] == [{"conversaId": 1, "custoIaUsd": 9}]
    dia_20 = cliente.get(f"{ROTA}?de=2026-11-20&ate=2026-11-20").json()["totais"]
    assert (dia_20["conversas"], dia_20["conversasSemCanal"]) == (1, 0)
    vazio = cliente.get(f"{ROTA}?de=2025-01-01&ate=2025-04-02").json()
    validador("Indicadores").validate(vazio)
    assert vazio["porDia"] == vazio["conferenciaDoCusto"] == []


@precisa_banco
def test_conferencia_do_periodo_vem_com_o_dia(cliente, engine):
    app.dependency_overrides[get_engine] = lambda: engine
    custo.conferir_fatura(engine, modulo_settings.get_settings(), lambda _: 3.0)
    ((dia, conferencia),) = custo.listar_conferencias(engine).items()

    achada = cliente.get(f"{ROTA}?de={dia}&ate={dia}&canal=sms").json()
    antes = cliente.get(f"{ROTA}?de=2025-01-01&ate=2025-01-01").json()

    validador("Indicadores").validate(achada)
    esperada = {"dia": str(dia)} | conferencia.model_dump(mode="json")
    assert achada["conferenciaDoCusto"] == [esperada]
    assert antes["conferenciaDoCusto"] == []


@precisa_banco
def test_indicadores_abrem_com_conferencia_ilegivel(cliente, engine):
    app.dependency_overrides[get_engine] = lambda: engine
    test_alertas.estragar(engine, custo.CHAVE_FATURA, dias=1)

    indicadores = cliente.get(f"{ROTA}?de=2026-11-20&ate=2026-11-20").json()

    validador("Indicadores").validate(indicadores)
    assert indicadores["conferenciaDoCusto"] is None


@precisa_banco
def test_totais_com_volume_nao_comparam_cada_conversa_com_a_tabela_inteira(engine):
    with engine.begin() as conexao:
        conexao.execute(text(VOLUME))
        conexao.execute(text("ANALYZE athena.eventos"))
        conexao.execute(text("SET LOCAL work_mem = '64kB'"))
        conexao.execute(text("SET LOCAL statement_timeout = '5s'"))
        parametros = {"inicio": INICIO, "fim": FIM, "canal": None}
        total = conexao.execute(medidas.TOTAIS, parametros).mappings().first()

    assert (total["conversas"], total["conversasSemCanal"]) == (40000, 0)
