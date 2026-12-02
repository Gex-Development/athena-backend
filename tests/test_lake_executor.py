import pytest

from athena.lake.executor import ExecutorAthena, FalhaLake, ate, literal
from tests.athena_falso import TEXTO, AthenaFalso, execucao, pagina

SQL = "SELECT a, b FROM fct_transacoes WHERE id_cliente = ?"
TETO = 1000


def rodar(falso, parametros=(TEXTO,), saida=None, **opcoes):
    def relogio():
        return len(falso.esperas) * 6.0 + len(falso.pedidos)

    lake = ExecutorAthena(falso, "grupo", TETO, saida, relogio, falso.esperas.append)
    return lake.executar(SQL, parametros, **opcoes)


def falhar(falso, **opcoes):
    with pytest.raises(FalhaLake) as falha:
        rodar(falso, **opcoes)
    assert TEXTO not in f"{falha.value!r}"
    return str(falha.value)


def test_espera_terminar_e_devolve_as_linhas_pelo_nome_da_coluna():
    falso = AthenaFalso(execucao("QUEUED"), execucao("RUNNING"), execucao(lidos=7))

    resultado = rodar(falso)

    assert resultado.linhas == [{"a": "1", "b": None}]
    assert (resultado.bytes_lidos, len(falso.esperas), falso.parou) == (7, 2, [])
    assert falso.pedidos[0] == {
        "QueryString": SQL,
        "WorkGroup": "grupo",
        "QueryExecutionContext": {"Catalog": "AwsDataCatalog", "Database": "gex_db_prod_silver"},
        "ExecutionParameters": [f"'{TEXTO}'"],
    }


def test_sem_parametro_e_com_saida_configurada():
    falso = AthenaFalso()

    rodar(falso, (), "s3://exemplo/")

    assert falso.pedidos[0]["ResultConfiguration"] == {"OutputLocation": "s3://exemplo/"}
    assert "ExecutionParameters" not in falso.pedidos[0]


@pytest.mark.parametrize(
    ("valor", "enviado"),
    [("x" * 1022, None), ("x' OR '1'='1", "'x'' OR ''1''=''1'"), ("2026-01-01", None)],
)
def test_parametro_vai_sempre_como_texto_do_sql(valor, enviado):
    assert literal(valor) == (enviado or f"'{valor}'")


@pytest.mark.parametrize("valor", ["x\0", "x" * 1023, "'" * 512])
def test_parametro_que_o_athena_nao_aceita_nao_sai(valor):
    falso = AthenaFalso()

    assert "parâmetro" in falhar(falso, parametros=(valor,))
    assert falso.pedidos == []


def test_junta_as_paginas_e_recusa_linhas_demais():
    paginas = [pagina(("a", "b"), ("1", "x"), proxima="p2"), pagina(("2", "y"))]
    falso = AthenaFalso(paginas=paginas)
    assert [li["a"] for li in rodar(falso, max_linhas=2).linhas] == ["1", "2"]
    assert falso.pedidos[2] == {"QueryExecutionId": "1", "MaxResults": 1000, "NextToken": "p2"}
    assert "linhas demais" in falhar(AthenaFalso(paginas=paginas), max_linhas=1)
    assert "linhas demais" in falhar(AthenaFalso(paginas=[pagina(*[("a", "b")] * 3002)]))
    assert len(rodar(AthenaFalso(paginas=[pagina(*[("a", "b")] * 3001)])).linhas) == 3000


def test_so_o_cabecalho_e_nenhuma_linha_e_sem_cabecalho_e_falha():
    assert rodar(AthenaFalso(paginas=[pagina(("a", "b"))])).linhas == []
    assert "cabeçalho" in falhar(AthenaFalso(paginas=[pagina(("1", "x"))]))


@pytest.mark.parametrize(
    ("estado", "parou"),
    [
        (execucao("RUNNING", TETO + 1), ["1"]),
        (execucao(lidos=TETO + 1), []),
        (execucao("CANCELLED", status={"StateChangeReason": "Bytes scanned limit hit"}), []),
    ],
)
def test_acima_do_teto_a_consulta_e_cancelada_ou_descartada(estado, parou):
    falso = AthenaFalso(estado)

    assert "teto de bytes" in falhar(falso)
    assert (falso.parou, len(falso.pedidos)) == (parou, 1)
    assert rodar(AthenaFalso(execucao(lidos=TETO))).bytes_lidos == TETO


def test_prazo_vencido_ou_fim_das_consultas_cancela_a_consulta():
    falso = AthenaFalso(*[execucao("RUNNING")] * 9)

    assert "prazo" in falhar(falso)
    assert (falso.parou, len(falso.esperas)) == (["1"], 3)
    assert "prazo" in falhar(AthenaFalso(paginas=[pagina(proxima="p")] * 20))
    curto, vencido = AthenaFalso(*[execucao("RUNNING")] * 9), AthenaFalso()
    assert "prazo" in ate(7.0, falhar, curto) and len(curto.esperas) == 1
    assert "prazo" in ate(0.0, falhar, vencido) and vencido.pedidos == []


def test_interrupcao_no_meio_cancela_a_consulta():
    falso = AthenaFalso(execucao("RUNNING"), KeyboardInterrupt())

    with pytest.raises(KeyboardInterrupt):
        rodar(falso)
    assert falso.parou == ["1"]


@pytest.mark.parametrize(
    ("fim", "mensagem"),
    [
        (execucao("FAILED", status={"AthenaError": {"ErrorCategory": 2}}), "recusou"),
        (execucao("FAILED", status={"StateChangeReason": TEXTO}), "não concluiu"),
        (execucao("CANCELLED"), "não concluiu"),
        (execucao(SubstatementType="CREATE_TABLE_AS_SELECT"), "leitura"),
    ],
)
def test_fim_sem_sucesso_vira_falha_sem_o_texto_do_lake(fim, mensagem):
    assert mensagem in falhar(AthenaFalso(fim))
