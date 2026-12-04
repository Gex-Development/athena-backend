import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from athena.lake.executor import Linha, ResultadoLake

DIAS = 400
CODIGO_ACEITO = re.compile(r"[A-Z0-9_-]{1,64}", re.ASCII)
JANELA = f"dt_dia >= current_date - INTERVAL '{DIAS}' DAY"
CADASTRO = """
cadastro AS (
  SELECT id_cliente, telefone, count(*) OVER (PARTITION BY telefone) AS clientes_no_telefone
  FROM (
    SELECT id_cliente, lower(to_hex(sha256(to_utf8(regexp_extract(
      regexp_replace(ds_telefone, '[^0-9]', ''), '^1?([2-9][0-8][0-9]{8})$', 1)))))
      AS telefone
    FROM dim_cliente
  )
)"""

Chave = tuple[str, str]


class ExecutorLake(Protocol):
    def executar(self, sql: str, parametros: Sequence[str]) -> ResultadoLake: ...


def codigo_sql(coluna: str) -> str:
    return f"regexp_replace(upper({coluna}), '-[BL][0-9]+$', '')"


def codigos_aceitos(codigos: Iterable[str]) -> list[str]:
    return [codigo for codigo in codigos if CODIGO_ACEITO.fullmatch(codigo)]


@dataclass
class Filtro:
    partes: list[str] = field(default_factory=list)
    parametros: list[str] = field(default_factory=list, repr=False)

    def em(self, modelo: str, valores: Collection[str]) -> None:
        if valores:
            lista = sorted(valores)
            self.partes.append(modelo.format(", ".join("?" * len(lista))))
            self.parametros += lista

    def sql(self) -> str:
        return "(" + " OR ".join(self.partes) + ")"


def consulta_das_compras(filtro: Filtro) -> str:
    return f"""
WITH {CADASTRO},
grupos AS (
  SELECT DISTINCT cd_gateway, id_grupo_pedido
  FROM fct_transacoes
  WHERE {JANELA} AND coalesce(fl_teste, 0) = 0 AND {filtro.sql()}
)
SELECT t.cd_gateway, t.id_grupo_pedido, t.id_transacao, t.id_transacao_gateway, t.id_cliente,
  t.dt_transacao_utc, t.cd_tipo_item, t.nm_produto, p.nm_produto_casa, t.vl_coletado_usd,
  t.qt_unidades,
  t.vl_coletado_usd - t.vl_iva_usd - t.vl_frete_cobrado_usd AS vl_sem_taxas_usd,
  c.telefone, c.clientes_no_telefone,
  e.id_evento, e.cd_tipo_evento, e.vl_evento_usd, e.vl_evento_iva_usd, e.dt_evento_utc,
  e.fl_data_aproximada
FROM (
  SELECT * FROM fct_transacoes WHERE {JANELA} AND coalesce(fl_teste, 0) = 0
) t
JOIN grupos g ON g.cd_gateway = t.cd_gateway AND g.id_grupo_pedido = t.id_grupo_pedido
LEFT JOIN (
  SELECT * FROM fct_eventos_pos_venda WHERE {JANELA}
) e ON e.id_transacao = t.id_transacao
LEFT JOIN cadastro c ON c.id_cliente = t.id_cliente
LEFT JOIN dim_produto p ON p.id_produto_casa = t.id_produto_casa"""


def ler_compras(lake: ExecutorLake, filtro: Filtro) -> dict[Chave, list[Linha]]:
    if not filtro.partes:
        return {}
    grupos: dict[Chave, list[Linha]] = {}
    linhas = lake.executar(consulta_das_compras(filtro), filtro.parametros).linhas
    for linha in sorted(
        linhas, key=lambda li: (li["dt_transacao_utc"] or "", li["id_transacao"] or "")
    ):
        grupos.setdefault((linha["cd_gateway"], linha["id_grupo_pedido"]), []).append(linha)
    return grupos


def unicas(linhas: Iterable[Linha], coluna: str) -> list[Linha]:
    return list({linha[coluna]: linha for linha in linhas if linha[coluna]}.values())


def momento(texto: str | None) -> datetime | None:
    return datetime.fromisoformat(texto).replace(tzinfo=UTC) if texto else None


def valor(texto: str | None) -> Decimal | None:
    return Decimal(texto) if texto else None
