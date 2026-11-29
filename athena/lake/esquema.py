from typing import NamedTuple

CATALOGO = "awsdatacatalog"
BANCO = "gex_db_prod_silver"
TABELA = "fct_transacoes"
NOME_COMPLETO = f"{BANCO}.{TABELA}"
COLUNA_DE_DATA = "dt_dia"
PARTICOES = ("cd_gateway", COLUNA_DE_DATA)
ANCORAS = frozenset({"id_cliente", "id_grupo_pedido", "id_transacao", "id_transacao_gateway"})


class Coluna(NamedTuple):
    tipo: str
    descricao: str


COLUNAS: dict[str, Coluna] = {
    "cd_gateway": Coluna("varchar", "plataforma da venda; partição"),
    "dt_dia": Coluna("date", "dia da transação em UTC; partição e filtro obrigatório"),
    "dt_transacao_utc": Coluna("timestamp", "momento da transação, em UTC"),
    "id_transacao": Coluna("varchar", "chave da linha"),
    "id_transacao_gateway": Coluna("varchar", "código que o cliente cita; pode ter sufixo -B00n"),
    "id_grupo_pedido": Coluna("varchar", "junta principal, upsell, downsell e renovação"),
    "id_cliente": Coluna("varchar", "SHA-256 do e-mail; banco_localizar calcula"),
    "id_conta": Coluna("varchar", "conta na plataforma"),
    "id_oferta": Coluna("varchar", "oferta vendida"),
    "nm_oferta": Coluna("varchar", "nome da oferta"),
    "id_produto_casa": Coluna("varchar", "produto no cadastro da GEX"),
    "nm_produto": Coluna("varchar", "nome do produto na plataforma"),
    "cd_tipo_item": Coluna("varchar", "front, upsell, downsell, bump ou renovação"),
    "cd_tipo_venda": Coluna("varchar", "tipo da venda"),
    "cd_metodo_pagamento": Coluna("varchar", "forma de pagamento"),
    "qt_unidades": Coluna("integer", "unidades do item"),
    "nr_ciclo": Coluna("integer", "ciclo da recorrência"),
    "fl_recorrente": Coluna("integer", "1 quando é recorrência"),
    "fl_teste": Coluna("integer", "1 quando é pedido de teste"),
    "vl_preco_usd": Coluna("decimal", "preço do item em dólar"),
    "vl_iva_usd": Coluna("decimal", "imposto em dólar"),
    "vl_frete_cobrado_usd": Coluna("decimal", "frete cobrado do cliente em dólar"),
    "vl_cupom_desconto_usd": Coluna("decimal", "desconto do cupom em dólar"),
    "vl_coletado_usd": Coluna("decimal", "total cobrado em dólar, com imposto"),
    "ds_cupom": Coluna("varchar", "cupom usado"),
}


def esquema_sqlglot() -> dict[str, dict[str, dict[str, dict[str, str]]]]:
    tipos = {nome: coluna.tipo.upper() for nome, coluna in COLUNAS.items()}
    return {CATALOGO: {BANCO: {TABELA: tipos}}}
