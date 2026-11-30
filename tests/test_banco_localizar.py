import json

import pytest

from athena.agentes.ferramentas import funcoes_do_atendimento
from athena.config.settings import Settings
from athena.ferramentas.banco import HORARIOS
from athena.ferramentas.banco_localizar import (
    COLUNAS,
    DICA,
    DICA_VAZIA,
    NAO_NEGUE,
    ferramenta_de_localizar,
)
from athena.ferramentas.registro import rodar
from athena.identificacao.chaves import resumo
from athena.lake.executor import ExecutorAthena
from tests.athena_falso import TEXTO, AthenaFalso, erro_aws, execucao
from tests.test_chatwoot_escrita import BASE

EMAIL, HASH = "ana@exemplo.com", resumo("ana@exemplo.com")
TABELA = "gex_db_prod_silver.fct_transacoes"


def com_linhas(*achadas):
    linhas = [[*COLUNAS], *([achada.get(nome) for nome in COLUNAS] for achada in achadas)]
    celulas = [{"Data": [{} if v is None else {"VarCharValue": v} for v in li]} for li in linhas]
    colunas = {"ColumnInfo": [{"Name": nome} for nome in COLUNAS]}
    return AthenaFalso(paginas=[{"ResultSet": {"Rows": celulas, "ResultSetMetadata": colunas}}])


def usar(falso=None, **argumentos):
    lake = ExecutorAthena(falso or com_linhas(), "grupo", 1000)
    return json.loads(rodar(ferramenta_de_localizar(lake), argumentos))


def test_acha_pelo_codigo_sem_o_final_de_renovacao():
    falso = com_linhas({"id_transacao_gateway": "AB12-B001", "id_cliente": HASH})

    saida = usar(falso, valor=" ab12-b002 ")

    [achado] = saida.pop("encontrados")
    assert saida == {
        "valor": "ab12-b002",
        "tabelasVerificadas": 1,
        "tabelasCandidatas": 1,
        "tabelas": [TABELA],
        "horarios": HORARIOS,
        "dica": DICA,
    }
    assert (achado["tabela"], achado["rowCount"]) == (TABELA, 1)
    assert achado["colunasProcuradas"] == ["id_transacao_gateway"] and "valores" not in achado
    [linha] = achado["rows"]
    assert dict(zip(achado["columns"], linha, strict=True))["id_cliente"] == HASH
    enviada = falso.pedidos[0]
    assert enviada["ExecutionParameters"] == ["'ab12'", *["'AB12'"] * 3]
    for trecho in (
        f"FROM {TABELA} WHERE dt_dia >= current_date - INTERVAL '400' DAY",
        "regexp_replace(upper(id_transacao_gateway), '-[BL][0-9]+$', '') IN (?)",
        "ORDER BY dt_transacao_utc DESC LIMIT 21",
    ):
        assert trecho in enviada["QueryString"]


def test_acha_pelo_hash_do_email_que_nao_vai_em_claro():
    falso = com_linhas({"id_cliente": HASH})

    saida = usar(falso, valor="  ANA@Exemplo.com ")

    assert saida["encontrados"][0]["colunasProcuradas"] == ["id_cliente"]
    enviada = falso.pedidos[0]
    assert enviada["ExecutionParameters"] == [f"'{HASH}'"]
    assert "upper(" not in enviada["QueryString"]


@pytest.mark.parametrize("coluna", ["id_cliente", "id_transacao", "id_grupo_pedido"])
def test_acha_pelo_id(coluna):
    saida = usar(com_linhas({coluna: HASH}), valor=HASH)

    assert saida["encontrados"][0]["colunasProcuradas"] == [coluna]


def test_varios_valores_numa_busca_so_dizem_quais_apareceram():
    falso = com_linhas({"id_grupo_pedido": "XY99", "id_cliente": HASH})

    saida = usar(falso, valor="XY99", valores=["XY99", EMAIL, "ZZ11"])

    assert saida["valores"] == ["XY99", EMAIL, "ZZ11"]
    assert saida["valoresEncontrados"] == ["XY99", EMAIL]
    assert saida["valoresNaoEncontrados"] == ["ZZ11"]
    [achado] = saida["encontrados"]
    assert achado["colunasProcuradas"] == ["id_grupo_pedido", "id_cliente"]
    assert achado["valores"] == ["XY99", EMAIL]
    assert saida["dica"] == f"{DICA} ZZ11: {DICA_VAZIA}"
    assert falso.pedidos[0]["QueryString"].endswith("LIMIT 61")


def test_sem_achado_explica_a_janela_e_o_que_a_base_nao_tem():
    saida = usar(valor="XY99")

    assert (saida["encontrados"], saida["dica"]) == ([], f"XY99: {DICA_VAZIA}")
    assert "400 dias" in ferramenta_de_localizar(None).descricao
    assert "400 dias" in DICA_VAZIA and "Não há telefone" in DICA_VAZIA


def test_teto_de_linhas_sai_com_aviso_e_nao_nega_o_valor_que_nao_coube():
    saida = usar(com_linhas(*[{"id_transacao": "XY99"}] * 41), valores=["XY99", "ZZ11"])

    assert saida["encontrados"][0]["rowCount"] == 40
    assert "Há mais de 40 linhas" in saida["nota"] and NAO_NEGUE in saida["nota"]
    assert saida["dica"] == DICA


@pytest.mark.parametrize(
    ("argumentos", "motivo"),
    [
        ({}, 'Informe "valor"'),
        ({"valor": " ", "valores": []}, 'Informe "valor"'),
        ({"valores": [f"XY{numero}" for numero in range(11)]}, "Até 10 valores"),
        ({"valor": "x" * 121}, "até 120 caracteres"),
        ({"valor": "# -B001"}, "até 120 caracteres"),
    ],
)
def test_valor_invalido_nao_vai_ao_lake(argumentos, motivo):
    falso = AthenaFalso()

    assert motivo in usar(falso, **argumentos)["erro"]
    assert falso.pedidos == []


@pytest.mark.parametrize("estado", [execucao(lidos=1001), erro_aws("AccessDeniedException")])
def test_falha_do_lake_nunca_vira_nao_existe(estado):
    erro = usar(AthenaFalso(estado), valor=EMAIL)["erro"]

    assert "Busca não concluída" in erro and NAO_NEGUE in erro
    assert TEXTO not in erro and EMAIL not in erro


@pytest.mark.parametrize("ligado", [True, False])
def test_o_agente_so_recebe_o_banco_com_o_lake_ligado(ligado):
    lake = ExecutorAthena(AthenaFalso(), "grupo", 1000) if ligado else None
    nomes = [f.name for f in funcoes_do_atendimento(Settings(**BASE), None, lake=lake)]

    do_banco = ["banco_tabelas", "banco_colunas", "banco_consultar", "banco_localizar"]
    assert [nome for nome in nomes if nome.startswith("banco_")] == (do_banco if ligado else [])
