import json

import pytest

from athena.ferramentas.banco import CORTE_INTERNO, HORARIOS, VAZIO, ferramentas_do_banco
from athena.ferramentas.registro import rodar
from athena.lake import esquema
from athena.lake.executor import ExecutorAthena
from athena.lake.travas import DATA_INVALIDA, RECUSA_FINANCEIRA, SEM_DATA
from tests.athena_falso import TEXTO, AthenaFalso, erro_aws, execucao, pagina

TETO = 1000
SQL = "SELECT id_transacao, nm_produto FROM fct_transacoes WHERE dt_dia >= DATE '2026-11-01'"


def usar(nome, falso=None, **argumentos):
    lake = ExecutorAthena(falso or AthenaFalso(), "grupo", TETO)
    prontas = {ferramenta.nome: ferramenta for ferramenta in ferramentas_do_banco(lake)}
    return json.loads(rodar(prontas[nome], argumentos))


def com_linhas(*linhas):
    return AthenaFalso(paginas=[pagina(("a", "b"), *linhas)])


def test_a_unica_tabela_e_a_fct_transacoes_com_o_filtro_e_o_que_falta():
    saida = usar("banco_tabelas")

    [(banco, [tabela])] = saida["schemas"].items()
    assert (banco, tabela["nome"]) == ("gex_db_prod_silver", "fct_transacoes")
    assert (saida["total_legiveis"], saida["encontradas"], saida["mostrando"]) == (1, 1, 1)
    [nota] = saida["notas"]
    assert "dt_dia >= DATE" in nota and "Não há telefone" in nota


@pytest.mark.parametrize(
    "nome",
    ["fct_transacoes", " FCT_Transacoes ", '"gex_db_prod_silver"."fct_transacoes"',
     "AwsDataCatalog.gex_db_prod_silver.fct_transacoes"],
)  # fmt: skip
def test_colunas_da_tabela(nome):
    saida = usar("banco_colunas", tabela=nome)

    assert saida["tabela"] == "gex_db_prod_silver.fct_transacoes"
    assert [coluna["nome"] for coluna in saida["colunas"]] == list(esquema.COLUNAS)
    assert all(coluna["tipo"] and coluna["comentario"] for coluna in saida["colunas"])
    assert saida["particoes"] == ["cd_gateway", "dt_dia"] and "dt_dia >= DATE" in saida["nota"]


@pytest.mark.parametrize("nome", [None, "", "outra", "gex_db_prod_gold.fct_transacoes"])
def test_outra_tabela_nao_existe(nome):
    assert (
        "A única é gex_db_prod_silver.fct_transacoes" in usar("banco_colunas", tabela=nome)["erro"]
    )


def test_consulta_devolve_as_linhas_em_texto():
    falso = com_linhas(("A1", None), ("A2", "Produto"))

    assert usar("banco_consultar", falso, sql=SQL) == {
        "columns": ["id_transacao", "nm_produto"],
        "rows": [["A1", None], ["A2", "Produto"]],
        "rowCount": 2,
        "limite": 50,
        "truncated": False,
        "horarios": HORARIOS,
    }
    enviada = falso.pedidos[0]
    assert enviada["QueryString"].endswith("LIMIT 51") and "ExecutionParameters" not in enviada


def test_consulta_sem_achado():
    saida = usar("banco_consultar", com_linhas(), sql=SQL)

    assert (saida["columns"], saida["rows"]) == (["id_transacao", "nm_produto"], [])
    assert (saida["truncated"], saida["nota"]) == (False, VAZIO)


@pytest.mark.parametrize(("colunas", "nota"),
    [("count(*) a, count(1) b", VAZIO), ("count(*) a, sum(1) b", None), ("*", None)])  # fmt: skip
@pytest.mark.parametrize("lida", ["0", None])
def test_so_a_contagem_zerada_leva_a_nota(colunas, nota, lida):
    sql = f"{SQL.replace('id_transacao, nm_produto', colunas)} AND id_cliente = 'abc'"
    saida = usar("banco_consultar", com_linhas((lida, lida)), sql=sql)
    assert (saida["rowCount"], saida.get("nota")) == (1, nota)


def test_limit_de_dentro_sai_com_aviso():
    sql = f"WITH c AS ({SQL} LIMIT 5) SELECT id_transacao, nm_produto FROM c"
    saida = usar("banco_consultar", com_linhas(("1", "x")), sql=sql)
    assert (saida["nota"], saida["truncated"]) == (CORTE_INTERNO, False)


def test_teto_de_linhas_sai_com_aviso():
    saida = usar("banco_consultar", com_linhas(*[("0", None)] * 3), sql=SQL, limite=2)

    assert (saida["rowCount"], saida["truncated"]) == (2, True)
    assert "o limite de 2:" in saida["nota"] and VAZIO not in saida["nota"]


@pytest.mark.parametrize(("linhas", "cortou"), [(2, False), (3, True)])
def test_limit_do_sql_que_corta_sai_com_aviso(linhas, cortou):
    falso = com_linhas(*[("1", "x")] * linhas)
    saida = usar("banco_consultar", falso, sql=f"{SQL} LIMIT 2")
    assert falso.pedidos[0]["QueryString"].endswith("LIMIT 3")
    assert (saida["limite"], saida["rowCount"], saida["truncated"]) == (2, 2, cortou)
    assert ("o limite de 2:" in saida.get("nota", "")) == cortou


def test_teto_de_tamanho_sai_com_aviso():
    saida = usar("banco_consultar", com_linhas(*[("1", "x" * 14_000)] * 3), sql=SQL)

    assert (saida["rowCount"], saida["truncated"]) == (2, True)
    assert "cortado por tamanho em 2 linhas" in saida["nota"]


@pytest.mark.parametrize(
    ("sql", "motivo"),
    [
        ("SELECT id_conta FROM fct_transacoes", SEM_DATA),
        (f"{SQL} UNION SELECT id_transacao, nm_produto FROM fct_transacoes", SEM_DATA),
        (SQL.replace("id_transacao, nm_produto", "sum(vl_preco_usd)"), RECUSA_FINANCEIRA),
        (SQL.replace("nm_produto", "vl_comissao_afiliado_usd"), "Coluna inexistente"),
        (SQL.replace("nm_produto", "token"), "Coluna inexistente"),
        (SQL.replace("fct_transacoes", "gex_db_prod_gold.x"), "Só existe gex_db_prod_silver"),
        (f"{SQL} AND dt_dia IS NULL", DATA_INVALIDA),
        ("DROP TABLE fct_transacoes", "Mande um SELECT"),
        (None, "Mande o SQL em texto"),
    ],
)
def test_consulta_recusada_nao_vai_ao_lake(sql, motivo):
    falso = AthenaFalso()

    assert motivo in usar("banco_consultar", falso, sql=sql)["erro"]
    assert falso.pedidos == []


@pytest.mark.parametrize(
    ("falso", "motivo"),
    [
        (AthenaFalso(execucao(lidos=TETO + 1)), "teto de bytes"),
        (AthenaFalso(execucao("FAILED", status={"StateChangeReason": TEXTO})), "não concluiu"),
        (AthenaFalso(erro_aws("AccessDeniedException")), "AccessDeniedException"),
    ],
)
def test_falha_do_lake_volta_clara_e_sem_o_texto_dele(falso, motivo):
    erro = usar("banco_consultar", falso, sql=SQL)["erro"]

    assert "Não consegui consultar o banco" in erro and motivo in erro
    assert TEXTO not in erro
