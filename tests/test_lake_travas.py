import pytest

from athena.lake import esquema, travas
from athena.lake.sql_leitura import SqlRecusado
from athena.lake.travas import LINHAS_MAXIMO, LINHAS_PADRAO, RECUSA_FINANCEIRA, SEM_DATA, validar

F, D = "FROM fct_transacoes", "dt_dia >= DATE '2026-11-01'"
A = f"{D} AND id_cliente = 'abc'"
COM_DATA = [
    D, "dt_dia > DATE '2026-11-01'", "dt_dia = current_date", "DATE '2026-11-01' <= dt_dia",
    "dt_dia BETWEEN DATE '2026-11-01' AND current_date", "dt_dia > now() - INTERVAL '7' DAY",
    "dt_dia IN (DATE '2026-11-01', DATE '2026-11-02')", f"fl_teste = 0 AND ({D} AND 1 = 1)",
    "(dt_dia = DATE '2026-11-01' OR dt_dia = DATE '2026-11-03')", "current_date = dt_dia",
    "dt_dia >= date_trunc('month', current_date)", "dt_dia >= date('2026-11-01')",
    "dt_dia >= date_add('day', -30, current_date)", "dt_dia >= from_iso8601_date('2026-11-01')",
    "dt_dia >= CAST(now() AT TIME ZONE 'America/Sao_Paulo' AS DATE)", f"{D} AND year(dt_dia) = 1",
    f"{D} AND date_format(dt_dia, '%Y') = '2026'", f"{D} AND CAST(dt_dia AS varchar) > '2026'",
    f"{D} AND dt_transacao_utc - dt_dia < INTERVAL '7' DAY", f"{D} AND nullif(ds_cupom, '') = 'A'",
    f"{D} AND (ds_cupom IS NULL)", f"{D} AND nm_produto LIKE 'Soda%'", f"{D} AND dt_dia <> now()",
    f"{D} AND dt_dia IN (SELECT dt_dia {F} WHERE {D})", f"{D} AND dt_dia < current_date",
    f"{D} AND dt_dia <= CAST(dt_transacao_utc AS DATE)", f"{D} AND date(dt_transacao_utc) = dt_dia",
    f"{D} AND dt_transacao_utc >= TIMESTAMP '2026-11-01 10:00:00'",
    "dt_dia >= CAST(at_timezone(now(), 'America/Sao_Paulo') AS DATE)",
    f"{D} AND dt_transacao_utc >= with_timezone(TIMESTAMP '2026-11-01 00:00:00', 'UTC')",
    "dt_dia BETWEEN date_trunc('month', current_date) AND last_day_of_month(current_date)",
    f"{D} AND dt_transacao_utc >= from_iso8601_timestamp('2026-11-01T00:00:00')",
    f"{D} AND dt_dia IS DISTINCT FROM current_date", "dt_dia >= current_date - INTERVAL '1' WEEK",
    f"{D} AND dt_dia <= DATE '2026-11-01' + INTERVAL '7' DAY",
    f"{D} AND dt_transacao_utc >= from_iso8601_timestamp('2026-11-01T00:00:00Z')",
    f"{D} AND dt_transacao_utc >= from_iso8601_timestamp('2026-11-01T00:00:00-03:00')",
    f"{D} AND dt_transacao_utc >= TIMESTAMP '2026-11-01 00:00:00 America/Sao_Paulo'",
]  # fmt: skip
SEM_FILTRO = [
    "1 = 1", "dt_dia <= DATE '2026-11-01'", "DATE '2026-11-01' > dt_dia", f"{D} OR fl_teste = 0",
    f"NOT ({D})", "dt_dia >= dt_dia", "dt_dia = dt_dia", "dt_dia IN (dt_dia)",
    "dt_dia NOT IN (current_date)", "dt_dia <> current_date", "dt_transacao_utc >= current_date",
    "dt_dia BETWEEN dt_dia AND current_date", f"dt_dia IN (SELECT dt_dia {F} WHERE {D})",
    f"dt_dia >= (SELECT dt_dia {F} WHERE {D})", "date_add('day', 1, dt_dia) = dt_dia",
]  # fmt: skip
DATA_QUE_NAO_VALE = [
    "{d} >= '2026-11-01'", "('2026-11-01') <= {d}", "{d} BETWEEN '2026-11-01' AND now()",
    "{d} IN (current_date, '2026-11-01')", "{d} >= 20261101", "{d} >= NULL", "{d} = true",
    "{d} >= CAST(NULL AS DATE)", "{d} BETWEEN current_date AND NULL", "{d} IS NULL",
    "{d} IS NOT NULL", "{d} LIKE '2026%'", "NOT {d} ILIKE '2026%'", "regexp_like({d}, '2026')",
    "{d} NOT IN (NULL)", "{d} <> ''", "{d} IS NOT DISTINCT FROM NULL", "NULL > {d}",
    "{d} >= TRY(CAST('x' AS DATE))", "{d} >= TRY_CAST(ds_cupom AS DATE)", "{d} >= 1 + 1",
    "{d} >= NULLIF(current_date, current_date)", "{d} >= date_parse('01/11/2026', '%Y-%m-%d')",
    "{d} >= CASE WHEN 1 = 2 THEN current_date END", "{d} >= CAST(ds_cupom AS DATE)",
    "{d} >= DATE '2026-02-30'", "{d} >= CAST('2026-11-01' AS varchar)", "{d} >= upper('x')",
    "{d} >= from_iso8601_date('01/11/2026')", "{d} >= current_date - NULL", "{d} <= ds_cupom",
    "{d} >= date_add('day', NULL, current_date)", "{d} >= coalesce(NULL, current_date)",
    "date({d}) <= NULL", "CAST({d} AS timestamp) <= '2026'", "date_trunc('month', {d}) = NULL",
    "fl_teste = 0 OR {d} = 1", "{d} >= TRY_CAST('2026-11-01' AS DATE)", "{d} >= DATE '20261101'",
    "{d} >= DATE '2026-W44-1'", "{d} >= now() AT TIME ZONE NULL", "{d} >= date()",
    "{d} >= date_trunc(NULL, current_date)", "{d} >= date_add(NULL, 1, current_date)",
    "({d}, cd_gateway) IN ((NULL, 'x'))", "at_timezone({d}, 'UTC') IS NULL",
    "{d} >= now() AT TIME ZONE ds_cupom", "{d} >= DATE '2026-11-01 00:00:00'",
    "{d} IS DISTINCT FROM NULL", "{d} >= at_timezone(now(), NULL)",
]  # fmt: skip
CONSULTAS_SEM_FILTRO = [
    f"SELECT 1 {F}",
    f"SELECT 1 {F} WHERE {D} UNION SELECT 1 {F}",
    f"WITH c AS (SELECT * {F}) SELECT 1 FROM c WHERE {D}",
    f"SELECT 1 FROM (SELECT * {F}) q WHERE {D}",
    f"SELECT 1 {F} WHERE {D} AND id_conta IN (SELECT id_conta {F})",
    f"SELECT 1 {F} a JOIN fct_transacoes b USING (id_conta) WHERE a.{D}",
    f"SELECT 1 {F} a LEFT JOIN fct_transacoes b ON a.{D} AND b.{D}",
    f"SELECT 1 {F} a RIGHT JOIN fct_transacoes b ON b.{D} WHERE a.{D}",
    f"SELECT 1 {F} a FULL JOIN fct_transacoes b ON b.{D} WHERE a.{D}",
    f"SELECT 1 {F} HAVING max(dt_dia) >= DATE '2026-11-01'",
    f"SELECT 1 {F} a WHERE a.{D} AND EXISTS (SELECT 1 {F} b WHERE a.{D})",
]
CONSULTAS_COM_FILTRO = [
    f"SELECT 1 {F} WHERE {D} UNION SELECT 1 {F} WHERE {D}",
    f"WITH c AS (SELECT * {F} WHERE {D}) SELECT id_conta FROM c",
    f"SELECT 1 {F} a JOIN fct_transacoes b ON a.id_conta = b.id_conta AND b.{D} WHERE a.{D}",
    f"SELECT 1 {F} a LEFT JOIN fct_transacoes b ON b.{D} WHERE a.{D}",
]
EMPRESA = [
    "SELECT sum(vl_preco_usd) {f}", "SELECT count(*) {f}", "SELECT nm_produto {f} GROUP BY 1",
    "SELECT 1 {f} HAVING true", "SELECT row_number() OVER (ORDER BY dt_dia) {f}",
    "SELECT 1 {f} ORDER BY 1 OFFSET 10", "SELECT (SELECT max(dt_dia) {f}) FROM (SELECT 1 {f}) q",
    "WITH c AS (SELECT * {f}) SELECT avg(vl_preco_usd) FROM c",
]  # fmt: skip
ANCORAS = [
    *(f"{coluna} = 'abc'" for coluna in sorted(esquema.ANCORAS)), "'abc' = id_cliente",
    "lower(id_transacao_gateway) IN ('abc', 'abd')", "(id_transacao = 'abc' OR id_cliente = 'abc')",
]  # fmt: skip
NAO_ANCORAS = [
    "cd_gateway = 'buygoods'", "nm_produto = 'abc'", "id_cliente = 'ab'", "id_cliente <> 'abc'",
    "id_cliente IN ('abc', 'a')", "id_cliente NOT IN ('abc')", "id_cliente LIKE 'abc%'",
    "id_cliente = id_conta", f"id_cliente IN (SELECT id_cliente {F} WHERE {D})",
    "(id_cliente = 'abc' OR fl_teste = 0)", "id_cliente > 'abc'", "substr(id_cliente, 1) = 'abc'",
]  # fmt: skip


@pytest.mark.parametrize("filtro", COM_DATA)
def test_filtro_de_data_aceito(filtro):
    assert validar(f"SELECT id_conta {F} WHERE {filtro}").sql


@pytest.mark.parametrize("sql", CONSULTAS_COM_FILTRO)
def test_filtro_em_toda_leitura_e_aceito(sql):
    assert validar(sql).sql


@pytest.mark.parametrize(
    "sql", [*CONSULTAS_SEM_FILTRO, *(f"SELECT 1 {F} WHERE {filtro}" for filtro in SEM_FILTRO)]
)
def test_leitura_sem_filtro_de_data_e_recusada(sql):
    with pytest.raises(SqlRecusado) as recusa:
        validar(sql)
    assert str(recusa.value) == SEM_DATA


@pytest.mark.parametrize("coluna", ["dt_dia", "t.dt_transacao_utc"])
@pytest.mark.parametrize("filtro", DATA_QUE_NAO_VALE)
@pytest.mark.parametrize("sql", ["SELECT id_conta {f}", "SELECT q.x FROM (SELECT 1 AS x {f}) q"])
def test_a_data_so_e_comparada_com_data(sql, filtro, coluna):
    onde = f"{F} t WHERE {D} AND ({filtro.format(d=coluna)})"
    with pytest.raises(SqlRecusado) as recusa:
        validar(sql.format(f=onde))
    assert str(recusa.value) == travas.DATA_INVALIDA


@pytest.mark.parametrize("sql", EMPRESA)
def test_numero_da_empresa_so_com_ancora(sql):
    with pytest.raises(SqlRecusado) as recusa:
        validar(sql.format(f=f"{F} WHERE {D}"))
    assert str(recusa.value) == RECUSA_FINANCEIRA
    assert validar(sql.format(f=f"{F} WHERE {A}")).sql


@pytest.mark.parametrize("ancora", ANCORAS)
def test_codigo_exato_de_cliente_ou_pedido_e_ancora(ancora):
    assert validar(f"SELECT count(*) {F} WHERE {D} AND {ancora}").sql


@pytest.mark.parametrize("filtro", NAO_ANCORAS)
def test_filtro_que_nao_e_ancora(filtro):
    with pytest.raises(SqlRecusado) as recusa:
        validar(f"SELECT count(*) {F} WHERE {D} AND {filtro}")
    assert str(recusa.value) == RECUSA_FINANCEIRA
    assert validar(f"SELECT id_conta {F} WHERE {D} AND {filtro}").sql


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT count(*) {F} a JOIN fct_transacoes b USING (id_conta) "
        f"WHERE a.{D} AND b.{D} AND a.id_cliente = 'abc'",
        f"SELECT 1 AS n {F} WHERE {A} UNION SELECT count(*) AS n {F} WHERE {D}",
        f"SELECT count(*) FROM (SELECT * {F} WHERE {D}) q WHERE q.id_cliente = 'abc'",
    ],
)
def test_ancora_de_uma_leitura_nao_vale_para_a_outra(sql):
    with pytest.raises(SqlRecusado, match="Consulta agregada"):
        validar(sql)


@pytest.mark.parametrize(
    ("limite", "no_sql", "linhas", "enviado"),
    [
        (None, "", LINHAS_PADRAO, 51), (10, "", 10, 11), (0, "", 1, 2),
        (999, "", LINHAS_MAXIMO, 201), ("100", "", 100, 101), (10.0, "", 10, 11), (-1, "", 1, 2),
        ("x", "", LINHAS_PADRAO, 51), (None, "LIMIT 5", 5, 6), (10, "LIMIT 500", 10, 11),
        (10**12, "", LINHAS_MAXIMO, 201), ("9" * 5000, "", LINHAS_MAXIMO, 201),
        (5, "LIMIT 5", 5, 6), (None, "LIMIT 1000000000", 50, 51), (None, "LIMIT 007", 7, 8),
        (None, f"LIMIT {'9' * 5000}", 50, 51), (-(10**12), "", 1, 2),
        (1e16, "", LINHAS_MAXIMO, 201), (10**4000, "", LINHAS_MAXIMO, 201),
    ],
)  # fmt: skip
def test_teto_de_linhas(limite, no_sql, linhas, enviado):
    consulta = validar(f"SELECT id_conta, 1 AS um {F} WHERE {D} {no_sql}", limite)

    assert (consulta.limite, consulta.colunas) == (linhas, ["id_conta", "um"])
    assert consulta.sql.endswith(f" LIMIT {enviado}") and consulta.sql.count("LIMIT") == 1


def test_teto_de_linhas_vale_para_o_union():
    assert validar(f"SELECT 1 {F} WHERE {D} UNION SELECT 1 {F} WHERE {D}").sql.endswith("LIMIT 51")


@pytest.mark.parametrize(("corte", "defeito"), [
    *((f"LIMIT {n}", "Use LIMIT") for n in ("0", "-1", "00", "1 + 1", "'5'", "NULL", "1.5")),
    *((f"OFFSET {n} LIMIT 5", "Use OFFSET") for n in ("0", "-1", "1 + 1", "'1'")),
])  # fmt: skip
def test_corte_invalido_e_recusado_em_toda_a_consulta(corte, defeito):
    consulta = f"SELECT id_conta AS x {F} WHERE {A} {corte}"
    for sql in (
        *(consulta, f"SELECT q.x FROM ({consulta}) q", f"WITH c AS ({consulta}) SELECT x FROM c"),
        f"SELECT id_conta {F} WHERE {A} AND id_conta IN ({consulta})",
        f"({consulta}) UNION ALL (SELECT 1 AS x {F} WHERE {A})",
    ):
        with pytest.raises(SqlRecusado, match=defeito):
            validar(sql)


@pytest.mark.parametrize(("sql", "interno"), [
    (f"SELECT id_conta {F} WHERE {A} LIMIT 5 OFFSET 1", False),
    (f"SELECT q.x FROM (SELECT id_conta AS x {F} WHERE {A} LIMIT 5) q", True),
    (f"SELECT id_conta {F} WHERE {D} LIMIT (5)", False),
    (f"WITH c AS (SELECT max(dt_dia) AS u {F} WHERE {A}) SELECT t.id_conta {F} t JOIN c "
     f"ON t.dt_dia = c.u WHERE t.{A.replace('AND ', 'AND t.')}", False),
])  # fmt: skip
def test_corte_de_dentro_e_marcado(sql, interno):
    assert validar(sql).corte_interno is interno


def test_limite_da_subconsulta_fica_e_cabe_no_lake():
    sql = "SELECT q.x FROM (SELECT id_conta AS x {f} WHERE {d} LIMIT {n}) q"

    assert " LIMIT 5) AS " in validar(sql.format(f=F, d=D, n=5)).sql
    for enorme in ("9" * 30, "1" + "0" * 19, "1" + "0" * 18):
        assert f" LIMIT {10**18}) AS " in validar(sql.format(f=F, d=D, n=enorme)).sql


@pytest.mark.parametrize(
    "sql",
    [None, 1, "DROP TABLE fct_transacoes",
     f"SELECT id_conta, id_conta {F} WHERE {D}", f"SELECT vl_comissao_afiliado_usd {F} WHERE {D}"],
)  # fmt: skip
def test_consulta_invalida_e_recusada(sql):
    with pytest.raises(SqlRecusado):
        validar(sql)


INTERVALOS = [
    f"SELECT id_conta {F} WHERE dt_dia >= current_date - {{i}}",
    f"SELECT id_conta {F} WHERE {D} AND {{i}} > {{i}}",
    f"SELECT current_date - {{i}} AS dia {F} WHERE {D}",
    f"SELECT id_conta {F} WHERE {D} ORDER BY current_date - {{i}}",
    f"SELECT id_conta {F} WHERE {D} AND dt_dia IN (SELECT current_date - {{i}} {F} WHERE {D})",
    f"WITH c AS (SELECT current_date - {{i}} AS dia {F} WHERE {D}) SELECT dia FROM c",
]


@pytest.mark.parametrize(
    "valor",
    [
        "'token'",
        "NULL",
        "qt_unidades",
        "'1234567890'",
        "'1 * INTERVAL ''7'' DAY) OR ((SELECT 1) = 1'",
    ],
)
@pytest.mark.parametrize("unidade", ["WEEK", "DAY"])
@pytest.mark.parametrize("consulta", INTERVALOS)
def test_intervalo_so_aceita_numero(valor, unidade, consulta):
    intervalo = f"INTERVAL {valor} {unidade}"
    with pytest.raises(SqlRecusado, match="INTERVAL só com número"):
        validar(consulta.format(i=intervalo))


@pytest.mark.parametrize("valor", ["'7'", "'-7'", "'+7'", "7", "+7", "'123456789'"])
@pytest.mark.parametrize("consulta", INTERVALOS)
def test_intervalo_com_numero_e_aceito(valor, consulta):
    for unidade in ("DAY", "WEEK"):
        validar(consulta.format(i=f"INTERVAL {valor} {unidade}"))
