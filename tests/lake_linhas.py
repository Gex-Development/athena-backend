import sqlglot
from sqlglot import exp

from athena.lake.executor import ExecutorAthena
from tests.athena_falso import AthenaFalso, pagina
from tests.lake_memoria import CLIENTE

DIMENSOES = {"dim_cliente", "dim_produto"}
FATOS = {"fct_transacoes", "fct_eventos_pos_venda", "fct_fulfillment"}
TELEFONE = "f" * 64
LINHA = {
    "cd_gateway": "buygoods",
    "id_grupo_pedido": "GRUPO1",
    "id_transacao": "t1",
    "id_transacao_gateway": "AAAA1111",
    "id_cliente": CLIENTE,
    "dt_transacao_utc": "2026-11-01 12:00:00.000000",
    "cd_tipo_item": "front",
    "nm_produto": "Produto X - 6 potes",
    "nm_produto_casa": "Produto X",
    "vl_coletado_usd": "110.00",
    "vl_sem_taxas_usd": "90.00",
    "telefone": TELEFONE,
    "clientes_no_telefone": "2",
    "id_evento": None,
    "cd_tipo_evento": None,
    "vl_evento_usd": None,
    "vl_evento_iva_usd": None,
    "dt_evento_utc": None,
    "fl_data_aproximada": None,
}
EVENTO = {
    "id_evento": "e1",
    "cd_tipo_evento": "refund_parcial",
    "vl_evento_usd": "20.00",
    "vl_evento_iva_usd": "2.00",
    "dt_evento_utc": "2026-11-05 08:00:00.000000",
    "fl_data_aproximada": "0",
}
UPSELL = {
    "id_transacao": "t2",
    "id_transacao_gateway": "AAAA2222",
    "dt_transacao_utc": "2026-11-01 12:05:00.000000",
    "cd_tipo_item": "upsell_1",
    "vl_coletado_usd": "55.00",
    "vl_sem_taxas_usd": "50.00",
}


def linha(*trocas, **campos):
    pronta = dict(LINHA)
    for troca in (*trocas, campos):
        pronta |= troca
    return pronta


class LakeComLinhas(ExecutorAthena):
    def __init__(self, *linhas):
        colunas = list(linhas[0] if linhas else LINHA)
        folha = pagina(colunas, *([li[c] for c in colunas] for li in linhas))
        nomes = [{"Name": coluna} for coluna in colunas]
        folha["ResultSet"]["ResultSetMetadata"]["ColumnInfo"] = nomes
        self.falso = AthenaFalso(paginas=[folha])
        super().__init__(self.falso, "grupo", 10**9)

    @property
    def sql(self):
        return self.falso.pedidos[0]["QueryString"]

    @property
    def parametros(self):
        return self.falso.pedidos[0]["ExecutionParameters"]


def conferir_leitura(sql, parametros):
    arvore = sqlglot.parse_one(sql, read="athena")
    locais = {cte.alias for cte in arvore.find_all(exp.CTE)}
    tabelas = [t for t in arvore.find_all(exp.Table) if t.name not in locais]
    assert {t.name for t in tabelas} <= DIMENSOES | FATOS and not any(t.db for t in tabelas)
    for tabela in tabelas:
        filtro = tabela.find_ancestor(exp.Select).args.get("where")
        datas = {c.name for c in filtro.find_all(exp.Column)} if filtro else set()
        assert tabela.name in DIMENSOES or "dt_dia" in datas, tabela.name
    assert sum(1 for _ in arvore.find_all(exp.Placeholder)) == len(parametros)
    assert not any(parametro.strip("'") in sql for parametro in parametros)
