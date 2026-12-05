from datetime import UTC, date, datetime

from pydantic import BaseModel
from sqlalchemy import Engine, text

NUMERO = "jsonb_path_query_first(dados, 'strict $.{} ? (@ >= 0)', silent => true)"
CUSTO = NUMERO.format("custoUsd") + "::numeric"
SEM_CUSTO = (
    f"COALESCE(trunc({NUMERO.format('semCusto')}::numeric), 0)"
    f" + (dados ? 'custoUsd' AND {CUSTO} IS NULL)::int"
)
PASSO_DE_TESTE = "teste_alerta"
REAL = f"dados->>'passo' IS DISTINCT FROM '{PASSO_DE_TESTE}'"
DO_CANAL = """AND (CAST(:canal AS text) IS NULL OR EXISTS (
          SELECT 1 FROM athena.eventos c
          WHERE c.conversa_id = {0}.conversa_id AND c.dados->>'canal' = :canal))"""
PASSOS = text(f"""
    SELECT COALESCE(dados->>'passo', tipo) AS passo,
           count(*) AS execucoes,
           count(*) FILTER (WHERE tipo = 'falhou') AS falhas,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duracao_ms)
               FILTER (WHERE tipo <> 'falhou') AS "p50Ms",
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duracao_ms)
               FILTER (WHERE tipo <> 'falhou') AS "p95Ms"
    FROM athena.eventos
    WHERE em_utc >= :inicio AND em_utc < :fim AND (duracao_ms IS NOT NULL OR tipo = 'falhou')
      AND {REAL} {DO_CANAL.format("eventos")}
    GROUP BY 1
    ORDER BY 1
""")
TOTAIS = text(f"""
    WITH periodo AS (
        SELECT * FROM athena.eventos
        WHERE em_utc >= :inicio AND em_utc < :fim AND {REAL}
    ),
    e AS (
        SELECT *, (em_utc AT TIME ZONE 'UTC')::date AS dia FROM periodo
        WHERE TRUE {DO_CANAL.format("periodo")}
    ),
    atendidas AS (
        SELECT r.id, EXTRACT(EPOCH FROM f.em_utc - r.em_utc) AS segundos
        FROM e r CROSS JOIN LATERAL (
            SELECT em_utc FROM athena.eventos
            WHERE conversa_id = r.conversa_id AND em_utc >= r.em_utc AND id > r.id
              AND (tipo IN ('sugerida', 'enviada', 'devolvida_humano')
                   OR tipo = 'passo' AND dados->>'passo' = 'decisao')
            ORDER BY em_utc, id LIMIT 1
        ) f
        WHERE r.tipo = 'recebida'
    )
    SELECT e.dia,
           count(DISTINCT e.conversa_id) FILTER (WHERE e.tipo = 'recebida') AS conversas,
           count(DISTINCT e.conversa_id) FILTER (WHERE e.tipo = 'recebida'
               AND NOT EXISTS (SELECT 1 FROM athena.eventos c
                   WHERE c.conversa_id = e.conversa_id AND c.dados ? 'canal'))
               AS "conversasSemCanal",
           count(*) FILTER (WHERE e.tipo = 'barrada_flood'
               AND e.dados->>'motivo' IS DISTINCT FROM 'ja_classificada') AS "barradasFlood",
           count(*) FILTER (WHERE e.tipo = 'devolvida_humano') AS "devolvidasHumano",
           count(*) FILTER (WHERE e.tipo = 'falhou') AS falhas,
           avg(CASE WHEN e.dados->>'confianca' = 'alta' THEN 1.0 ELSE 0.0 END)
               FILTER (WHERE e.tipo = 'classificada' AND e.dados->>'confianca' IS NOT NULL)
               AS "pctConfiancaAlta",
           percentile_cont(0.95) WITHIN GROUP (ORDER BY a.segundos) AS "latenciaP95Seg",
           COALESCE(sum({CUSTO}), 0) AS "custoIaUsd",
           COALESCE(sum({SEM_CUSTO}), 0) AS "chamadasSemCusto"
    FROM e LEFT JOIN atendidas a USING (id)
    GROUP BY GROUPING SETS ((e.dia), ())
    ORDER BY e.dia NULLS FIRST
""")
CONVERSAS = text(f"""
    SELECT conversa_id AS "conversaId", sum({CUSTO}) AS "custoIaUsd"
    FROM athena.eventos
    WHERE em_utc >= :inicio AND em_utc < :fim AND {CUSTO} IS NOT NULL
      AND conversa_id IS NOT NULL
      {DO_CANAL.format("eventos")}
    GROUP BY 1
    ORDER BY 2 DESC, 1
    LIMIT :limite
""")


class PassoMedido(BaseModel):
    passo: str
    execucoes: int
    falhas: int
    p50Ms: float | None
    p95Ms: float | None


class Totais(BaseModel):
    conversas: int
    conversasSemCanal: int
    barradasFlood: int
    devolvidasHumano: int
    falhas: int
    pctConfiancaAlta: float | None
    latenciaP95Seg: float | None
    custoIaUsd: float
    chamadasSemCusto: int


class TotaisDoDia(Totais):
    dia: date


class CustoConversa(BaseModel):
    conversaId: int
    custoIaUsd: float


def inicio_do_dia_utc(agora: datetime | None = None) -> datetime:
    agora = (agora or datetime.now(UTC)).astimezone(UTC)
    return agora.replace(hour=0, minute=0, second=0, microsecond=0)


def periodo(inicio: datetime, fim: datetime) -> dict[str, datetime]:
    if inicio.utcoffset() is None or fim.utcoffset() is None:
        raise ValueError("o período precisa de datas com fuso")
    return {"inicio": inicio, "fim": fim}


def medir_passos(
    engine: Engine, inicio: datetime, fim: datetime, canal: str | None = None
) -> list[PassoMedido]:
    parametros = periodo(inicio, fim) | {"canal": canal}
    with engine.connect() as conexao:
        linhas = conexao.execute(PASSOS, parametros).mappings()
        return [PassoMedido.model_validate(dict(linha)) for linha in linhas]


def medir_totais(
    engine: Engine, inicio: datetime, fim: datetime, canal: str | None = None
) -> tuple[Totais, list[TotaisDoDia]]:
    parametros = periodo(inicio, fim) | {"canal": canal}
    with engine.connect() as conexao:
        linhas = [dict(linha) for linha in conexao.execute(TOTAIS, parametros).mappings()]
    return (
        Totais.model_validate(linhas[0]),
        [TotaisDoDia.model_validate(linha) for linha in linhas[1:]],
    )


def conversas_mais_caras(
    engine: Engine, inicio: datetime, fim: datetime, canal: str | None = None, limite: int = 20
) -> list[CustoConversa]:
    parametros = periodo(inicio, fim) | {"canal": canal, "limite": limite}
    with engine.connect() as conexao:
        linhas = conexao.execute(CONVERSAS, parametros).mappings()
        return [CustoConversa.model_validate(dict(linha)) for linha in linhas]
