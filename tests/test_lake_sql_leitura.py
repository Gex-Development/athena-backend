import logging
import traceback
from string import Template

import pytest

from athena.lake import esquema
from athena.lake.sql_leitura import DIALETO, MAX_SQL, SqlRecusado, ler, qualificar

T, F = "fct_transacoes", "FROM fct_transacoes"
SEGREDO = "frase_inventada_do_cliente"
LEITURAS = """
SELECT ID_CLIENTE, Nm_Produto FROM AwsDataCatalog.gex_db_prod_silver.$T -- fim
SELECT date_format(dt_transacao_utc AT TIME ZONE 'America/Sao_Paulo', '%d/%m/%Y') $F;;
SELECT CAST(vl_coletado_usd AS varchar) || ' USD', TRY_CAST(ds_cupom AS decimal(9, 2)) $F
SELECT date_trunc('week', dt_dia), date_diff('day', dt_dia, now()), INTERVAL '1' DAY $F; -- fim
SELECT try(CAST(max(id_conta) AS integer)), cardinality(array_agg(id_conta)), if(1 = 1, 1, 0) $F
SELECT lower(id_conta) AS x, count(*) AS n $F GROUP BY 1 ORDER BY n DESC, lower(x)
((WITH c AS (SELECT * $F) SELECT id_cliente FROM c LIMIT 5));
SELECT lag(1) OVER (ORDER BY a.dt_dia ROWS 1 PRECEDING) $F a LEFT OUTER JOIN $T b USING (id_conta)
SELECT DISTINCT CASE WHEN fl_teste = 0 THEN 'n' END $F WHERE ds_cupom ILIKE '%x%' AND 1 IS NOT NULL
WITH $T AS (SELECT * $F) SELECT count(*), coalesce(min(ds_cupom), 'DROP TABLE x; --') $F
(SELECT id_cliente $F) UNION (SELECT id_cliente $F) ORDER BY id_cliente LIMIT 3
WITH c AS (SELECT sum(vl_iva_usd) AS vl_iva_usd, id_conta AS x $F) SELECT q.x FROM c AS q
SELECT round(avg(vl_iva_usd), 2) AS VL_IVA_USD, sum(vl_iva_usd) AS total $F
"""
COMANDOS = [
    f"INSERT INTO {T} SELECT 1", f"UPDATE {T} SET fl_teste = 1", f"DELETE {F}", "VALUES (1)", "",
    f"MERGE INTO {T} t USING x ON t.a = x.a WHEN MATCHED THEN DELETE", "CREATE TABLE x AS SELECT 1",
    f"DROP TABLE {T}", f"ALTER TABLE {T} ADD COLUMNS (x int)", "EXPLAIN SELECT 1", f"TABLE {T}",
    "UNLOAD (SELECT 1) TO 's3://x' WITH (format = 'parquet')", "EXECUTE q", "--x", "SHOW TABLES",
    "USING EXTERNAL FUNCTION f(x VARCHAR) RETURNS VARCHAR LAMBDA 'l' SELECT f('a')", "SELECT 'abc",
    f"(SELECT 1 {F}) LIMIT 3", f"SELECT 1 {F}; DROP TABLE x", f"SELECT '\0' {F}", "SET SESSION x=1",
    f"SELECT id_cliente {F} -- {'x' * MAX_SQL}",
]  # fmt: skip
RECUSAS = """
INTO: SELECT * INTO x $F | TABLE SAMPLE: SELECT 1 $F TABLESAMPLE BERNOULLI (10)
UNNEST: SELECT x $F JOIN UNNEST(sequence(1, 9)) u(x) ON TRUE | PLACEHOLDER: SELECT ? $F
função de tabela: SELECT 1 FROM TABLE(f(q => 'x')) | desconhecida: SELECT checksum(ds_cupom) $F
SELECT KIND: SELECT AS STRUCT id_conta $F | DISTINCT ON: SELECT DISTINCT ON (ds_cupom) 1 $F
RECURSIVE: WITH RECURSIVE r(n) AS (SELECT 1 $F) SELECT n FROM r
ON ou USING: SELECT a.id_cliente $F a, $T b | JOIN METHOD: SELECT 1 $F a ASOF JOIN $T b ON TRUE
tipo de: SELECT 1 $F a CROSS JOIN $T b ON TRUE | tipo de: SELECT 1 $F a STRAIGHT_JOIN $T b ON TRUE
no apelido: SELECT a.y $F a (x, y) | no apelido: WITH c AS (SELECT 1 $F) SELECT y FROM c AS d (y)
no apelido: SELECT x FROM (SELECT 1 $F) c (x) | outra coluna: SELECT (vl_iva_usd) AS VL_PRECO_USD $F
outra coluna: SELECT sum(vl_iva_usd) AS vl_preco_usd $F | outra coluna: SELECT 1 AS vl_iva_usd $F
outra coluna: WITH c AS (SELECT vl_iva_usd AS x $F) SELECT max(x) AS vl_preco_usd FROM c
outra coluna: SELECT vl_iva_usd + vl_preco_usd AS vl_iva_usd $F
UNION trocado: SELECT vl_preco_usd $F UNION SELECT vl_iva_usd $F
UNION trocado: SELECT * FROM (SELECT vl_preco_usd $F) EXCEPT SELECT vl_iva_usd $F
no apelido: WITH c (vl_preco_usd) AS (SELECT vl_iva_usd $F) SELECT vl_preco_usd FROM c
LIMIT EXPRESSIONS: SELECT 1 $F LIMIT 5 BY id_conta | STAR ILIKE: SELECT * ILIKE 'x' $F
MATERIALIZED: WITH a AS MATERIALIZED (SELECT 1 $F) SELECT 1 FROM a | Coluna: SELECT lower(*) $F
IS TRUE: SELECT (ds_cupom = 'a') IS NOT TRUE $F | BY_NAME: SELECT 1 $F UNION BY NAME SELECT 1 $F
EXCLUDE: SELECT sum(1) OVER (ROWS 1 PRECEDING EXCLUDE TIES) $F | precisa ler: SELECT 1
unidade: SELECT date_trunc('ana@exemplo.com', dt_dia) $F | unidade: SELECT INTERVAL '1' email $F
unidade: SELECT date_add('a@b.co', 1, dt_dia) $F | unidade: SELECT extract(email FROM dt_dia) $F
banco_localizar: SELECT 'ana@exemplo.com' $F | banco_localizar: SELECT 1 AS "a@b.co" $F
Apelido: SELECT id_conta AS x $F WHERE x = 'a' | Apelido: SELECT count(*) AS n $F HAVING n > 1
Apelido: SELECT id_conta AS x $F GROUP BY 1 ORDER BY max(x) | sem colunas: SELECT $F
Apelido: SELECT fl_teste AS a, a + a AS b $F | outra tabela: SELECT (SELECT 1 FROM outra) $F
outra tabela: SELECT 1 FROM outro.$T | outra tabela: SELECT 1 FROM outro.gex_db_prod_silver.$T
outra tabela: SELECT 1 FROM (WITH o AS (SELECT 1 $F) SELECT 1 FROM o) q JOIN o ON TRUE
"""
POSICOES = """
SELECT {c} $F | SELECT 1 $F WHERE {c} > 1 | SELECT 1 $F GROUP BY {c} | SELECT 1 $F HAVING {c} > 1
SELECT 1 $F HAVING count_if({c} > 1) > 0 | SELECT 1 $F ORDER BY {c} | SELECT min(a.{c}) $F a
SELECT rank() OVER (ORDER BY {c}) $F | SELECT 1 $F UNION SELECT 1 $F ORDER BY {c}
SELECT 1 $F UNION SELECT 1 $F ORDER BY $T.{c} | SELECT 1 $F HAVING sum({c}) > 1
SELECT 1 $F UNION SELECT 1 $F ORDER BY (SELECT a.{c} FROM awsdatacatalog.gex_db_prod_silver.$T a)
"""
SIGILOSOS = """
SELECT $S 1 | SELECT "$S" $F | SELECT "$S"('x') $F | VACUUM $S | SELECT (SELECT '$S') $F GROUP BY 1
"""


def casos(texto):
    linhas = Template(texto).substitute(T=T, F=F, S=SEGREDO).strip().splitlines()
    return [sql for linha in linhas for sql in linha.split(" | ")]


def conferir(sql):
    return qualificar(ler(sql))


@pytest.mark.parametrize("sql", casos(LEITURAS))
def test_leitura_comum_passa(sql):
    assert conferir(sql).sql(dialect=DIALETO)


@pytest.mark.parametrize("sql", COMANDOS)
def test_so_um_comando_de_leitura(sql):
    with pytest.raises(SqlRecusado):
        ler(sql)


@pytest.mark.parametrize("caso", casos(RECUSAS))
def test_construcao_fora_da_gramatica_e_recusada(caso):
    motivo, _, sql = caso.partition(": ")
    with pytest.raises(SqlRecusado, match=motivo):
        conferir(sql)


@pytest.mark.parametrize("sql", casos(POSICOES))
def test_coluna_fora_do_catalogo_e_recusada_com_a_lista_certa(sql):
    for coluna in ("vl_comissao_afiliado_usd", "email", '"$path"'):
        with pytest.raises(SqlRecusado) as recusa:
            conferir(sql.format(c=coluna))
        assert all(nome in str(recusa.value) for nome in esquema.COLUNAS)


def test_asterisco_e_having_saem_so_com_colunas_do_catalogo():
    saida = conferir(f"SELECT * {F} HAVING sum(vl_iva_usd) > 1")
    assert saida.named_selects == list(esquema.COLUNAS)
    assert f'HAVING SUM("{T}"."vl_iva_usd") > 1' in saida.sql(dialect=DIALETO)


def test_sql_profundo_ate_o_teto_de_nos_nao_estoura_a_pilha():
    for profundo in ("+".join(["1"] * 1200), " AND ".join(["fl_teste = 0"] * 400)):
        assert conferir(f"SELECT {profundo} {F}").sql(dialect=DIALETO)
    with pytest.raises(SqlRecusado, match="grande demais"):
        conferir(f"SELECT {'+'.join(['fl_teste'] * 900)} {F}")


@pytest.mark.parametrize(
    "sql",
    [f"SELECT {'+'.join(['1'] * 4000)} {F}", f"SELECT {'(' * 3000}1{')' * 3000} {F}",
     f"SELECT 1 {F} GROUP BY {','.join('1' * 26)}", f"SELECT {','.join('*' * 6)} {F}",
     f"SELECT 1 {F}" + f" JOIN {T} USING (id_conta)" * 11],
)  # fmt: skip
def test_consulta_que_cresceria_demais_e_recusada_sem_expandir(sql):
    with pytest.raises(SqlRecusado, match="grande demais"):
        ler(sql)


@pytest.mark.parametrize("sql", casos(SIGILOSOS))
def test_texto_do_sql_nao_vai_ao_log_nem_a_recusa(sql, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(SqlRecusado) as recusa:
        conferir(sql)
    assert SEGREDO not in caplog.text + "".join(traceback.format_exception(recusa.value))
