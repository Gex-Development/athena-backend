import re
import sqlite3
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from athena.lake.executor import ResultadoLake

CLIENTE, OUTRO = "c" * 64, "d" * 64
DIAS_NO_ATHENA = "current_date - INTERVAL '400' DAY"
DIAS_NO_SQLITE = "date('now', '-400 day')"


def dia(atras):
    return (datetime.now(UTC) - timedelta(days=atras)).date().isoformat()


TABELAS = {
    "fct_transacoes": {
        "cd_gateway": "buygoods", "dt_dia": dia(9), "id_grupo_pedido": "GRUPO1",
        "id_transacao": "t1", "id_transacao_gateway": "AAAA1111", "id_cliente": CLIENTE,
        "dt_transacao_utc": "2026-11-01 12:00:00", "cd_tipo_item": "front", "fl_teste": 0,
        "id_produto_casa": "p1", "nm_produto": "Produto X - 6 potes", "vl_preco_usd": 100,
        "vl_coletado_usd": 110, "vl_iva_usd": 7, "vl_frete_cobrado_usd": 13,
        "qt_unidades": None,
    },
    "fct_eventos_pos_venda": {
        "cd_gateway": "buygoods", "dt_dia": dia(5), "id_evento": "e1", "id_transacao": "t1",
        "cd_tipo_evento": "refund_parcial", "vl_evento_usd": 20, "vl_evento_iva_usd": 2,
        "dt_evento_utc": "2026-11-05 08:00:00", "fl_data_aproximada": 0,
    },
    "fct_fulfillment": {
        "cd_gateway": "buygoods", "dt_dia": dia(7), "id_fulfillment": "f1", "id_transacao": "t1",
        "ds_tracking": "RASTREIO1", "nm_transportadora": "USPS", "cd_status_entrega": "processado",
        "dt_fulfillment_utc": "2026-11-03 10:00:00",
    },
    "dim_cliente": {"id_cliente": CLIENTE, "ds_telefone": "+1 (205) 555-0100"},
    "dim_produto": {"id_produto_casa": "p1", "nm_produto_casa": "Produto X"},
}  # fmt: skip


def da_tabela(tabela):
    return lambda **campos: (tabela, TABELAS[tabela] | campos)


compra, evento, envio, cadastro, produto = map(da_tabela, TABELAS)


def extrair(texto, padrao, parte):
    achado = re.search(padrao, texto or "")
    return achado[parte] if achado else None


FUNCOES = {
    "to_utf8": (1, lambda texto: texto and texto.encode()),
    "sha256": (1, lambda dado: dado and sha256(dado).digest()),
    "to_hex": (1, lambda dado: dado and dado.hex().upper()),
    "regexp_replace": (3, lambda texto, padrao, novo: texto and re.sub(padrao, novo, texto)),
    "regexp_extract": (3, extrair),
}


class LakeEmMemoria:
    def __init__(self, *linhas):
        self.pedidos = []
        self.banco = sqlite3.connect(":memory:")
        for nome, (argumentos, funcao) in FUNCOES.items():
            self.banco.create_function(nome, argumentos, funcao)
        for tabela, colunas in TABELAS.items():
            self.banco.execute(f"CREATE TABLE {tabela} ({', '.join(colunas)})")
        for tabela, linha in linhas:
            marcas = ", ".join("?" * len(linha))
            self.banco.execute(f"INSERT INTO {tabela} VALUES ({marcas})", [*linha.values()])

    def executar(self, sql, parametros):
        self.pedidos.append((sql, parametros))
        lidas = self.banco.execute(sql.replace(DIAS_NO_ATHENA, DIAS_NO_SQLITE), parametros)
        colunas = [coluna for coluna, *_ in lidas.description]
        textos = ([None if v is None else str(v) for v in linha] for linha in lidas)
        return ResultadoLake([dict(zip(colunas, linha, strict=True)) for linha in textos])
