from dataclasses import dataclass

from athena.ferramentas.contratos import Rastreio, SaidaRastreio
from athena.identificacao.janela import normalizar_codigo
from athena.lake.compras import JANELA, ExecutorLake, codigo_sql, codigos_aceitos, momento, unicas
from athena.lake.executor import Linha

SEM_TRANSPORTADORA = "nao_identificada"
CONSULTA = f"""
SELECT t.id_cliente, t.id_transacao_gateway, f.id_fulfillment, f.ds_tracking, f.nm_transportadora,
  f.cd_status_entrega, f.dt_fulfillment_utc, f.dt_checagem_remessa
FROM (
  SELECT id_transacao, id_transacao_gateway, id_cliente
  FROM fct_transacoes
  WHERE {JANELA} AND coalesce(fl_teste, 0) = 0 AND cd_gateway = ?
    AND ({codigo_sql("id_transacao_gateway")} = ? OR {codigo_sql("id_grupo_pedido")} = ?)
) t
LEFT JOIN (
  SELECT * FROM fct_fulfillment WHERE {JANELA} OR dt_dia IS NULL
) f ON f.id_transacao = t.id_transacao"""


def rastreio_da(linha: Linha) -> Rastreio:
    transportadora = linha["nm_transportadora"]
    return Rastreio(
        codigo_rastreio=linha["ds_tracking"] or None,
        transportadora=transportadora if transportadora != SEM_TRANSPORTADORA else None,
        status=linha["cd_status_entrega"],
        enviado_em=momento(linha["dt_fulfillment_utc"]),
        atualizado_em=momento(linha.get("dt_checagem_remessa")),
    )


@dataclass(frozen=True)
class RastreiosDoLake:
    lake: ExecutorLake

    def rastreios(self, codigo: str, plataforma: str) -> SaidaRastreio:
        codigo = normalizar_codigo(codigo)
        if not codigos_aceitos([codigo]):
            return SaidaRastreio(situacao="pedido_nao_achado")
        parametros = [plataforma.strip().lower(), codigo, codigo]
        linhas = self.lake.executar(CONSULTA, parametros).linhas
        do_codigo = [li for li in linhas if codigo == normalizar_codigo(li["id_transacao_gateway"])]
        escolhidas = do_codigo or linhas
        if not escolhidas:
            return SaidaRastreio(situacao="pedido_nao_achado")
        if len({linha["id_cliente"] for linha in escolhidas}) > 1:
            return SaidaRastreio(situacao="dois_clientes")
        envios = map(rastreio_da, unicas(escolhidas, "id_fulfillment"))
        return SaidaRastreio(rastreios=sorted(envios, key=lambda e: e.codigo_rastreio is None))
