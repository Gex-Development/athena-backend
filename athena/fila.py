import re
from collections.abc import Collection
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from psycopg.errors import UniqueViolation
from sqlalchemy import Connection, Engine, TextClause, text
from sqlalchemy.exc import IntegrityError

from athena.eventos.registro import TipoEvento, registrar

POSSE_SEGUNDOS = 360
MAX_TENTATIVAS = 4
TROCA_EM_CURSO_SEGUNDOS = 120
ESPERAS = (30, 120, 600)
NOME_DE_FALHA = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
ENFILEIRAR = text("""
    INSERT INTO athena.fila (mensagem_id, conversa_id, caixa_id)
    VALUES (:mensagem, :conversa, :caixa)
    ON CONFLICT (mensagem_id) DO NOTHING
    RETURNING id
""")
AGRUPADA = {"passo": "entrada", "acao": "agrupada"}
RECLASSIFICAR = {"passo": "entrada", "acao": "reclassificar"}
ULTIMA_DO_CLIENTE = text("""
    SELECT f.id, f.estado FROM athena.fila f
    WHERE f.conversa_id = :conversa AND f.caixa_id = :caixa
      AND (f.estado = 'executando'
           OR EXISTS (SELECT 1 FROM athena.eventos e
                      WHERE e.conversa_id = :conversa AND e.tipo = 'classificada'))
    ORDER BY f.mensagem_id DESC
    LIMIT 1
    FOR UPDATE OF f
""")
MESMO_TIME = text("""
    WITH ultimo AS (
        SELECT CAST(e.dados->>'time' AS bigint) AS pedido FROM athena.eventos e
        WHERE e.conversa_id = :conversa AND e.tipo = 'passo'
          AND e.dados->>'acao' = 'reclassificar'
        ORDER BY e.id DESC
        LIMIT 1
    )
    SELECT EXISTS (SELECT 1 FROM ultimo WHERE pedido = :time)
        OR (EXISTS (SELECT 1 FROM athena.chatwoot_gravacoes g
                    WHERE g.conversa_id = :conversa
                      AND (g.times = jsonb_build_array(CAST(:time AS bigint))
                           OR g.times->-1 = to_jsonb(CAST(:time AS bigint)) AND EXISTS (
                               SELECT 1 FROM athena.eventos t
                               WHERE t.conversa_id = :conversa AND t.tipo = 'passo'
                                 AND t.dados->>'acao' = 'tentou_time'
                                 AND t.dados->>'time' = CAST(:time AS text)
                                 AND t.em_utc > now() - make_interval(secs => :em_curso))))
            AND NOT EXISTS (SELECT 1 FROM ultimo WHERE pedido = :anterior))
""")
TRAVAR_ITEM = text("SELECT id FROM athena.fila WHERE id = :id AND posse = :posse FOR UPDATE")
PEDIDA_DURANTE = text("""
    SELECT EXISTS (
        SELECT 1 FROM athena.fila f JOIN athena.eventos e ON e.conversa_id = f.conversa_id
        WHERE f.id = :id AND f.posse = :posse AND e.tipo = 'passo'
          AND e.dados->>'acao' = 'reclassificar' AND e.dados->>'fila' = CAST(:id AS text)
          AND e.em_utc >= f.posse_ate - make_interval(secs => :segundos))
""")
TRAVAR_VENCIDAS = text(
    "SELECT id FROM athena.fila WHERE estado = 'executando' AND posse_ate < now() FOR UPDATE"
)
PEDIDAS_VENCIDAS = text("""
    SELECT f.id FROM athena.fila f
    WHERE f.id = ANY(CAST(:ids AS bigint[])) AND EXISTS (
          SELECT 1 FROM athena.eventos e
          WHERE e.conversa_id = f.conversa_id AND e.tipo = 'passo'
            AND e.dados->>'acao' = 'reclassificar' AND e.dados->>'fila' = CAST(f.id AS text)
            AND e.em_utc >= f.posse_ate - make_interval(secs => :segundos))
""")
REABRIR = text("""
    UPDATE athena.fila
    SET estado = 'pendente', tentativas = 0, disponivel_em = now(), posse = NULL,
        posse_ate = NULL, gravando_em = NULL, nota_em = NULL, falha_passo = NULL,
        falha_erro = NULL
    WHERE id = :id AND estado IN ('concluida', 'morta')
""")
JA_CLASSIFICADA = text("""
    SELECT EXISTS (
        SELECT 1 FROM athena.eventos c
        WHERE c.conversa_id = :conversa AND c.tipo = 'classificada'
          AND c.dados->>'fila' IS DISTINCT FROM CAST(:id AS text)
          AND NOT EXISTS (
              SELECT 1 FROM athena.eventos r
              WHERE r.conversa_id = :conversa AND r.tipo = 'passo'
                AND (r.dados->>'acao' = 'reclassificar' AND r.id > c.id
                     OR r.dados->>'acao' = 'agrupada' AND r.dados->'fila' = c.dados->'fila'
                        AND r.dados->>'atendidaPela' = CAST(:id AS text)))
          AND EXISTS (
              SELECT 1 FROM athena.fila f
              WHERE f.id = CAST(c.dados->>'fila' AS bigint) AND f.estado = 'concluida'))
""")
MENSAGENS_AGRUPADAS = text("""
    SELECT f.mensagem_id FROM athena.eventos e
    JOIN athena.fila f ON f.id = CAST(e.dados->>'fila' AS bigint)
    WHERE e.conversa_id = :conversa AND e.tipo = 'passo' AND e.dados->>'acao' = 'agrupada'
      AND CAST(e.dados->>'atendidaPela' AS bigint) = :id
    ORDER BY 1
""")
TIME_PEDIDO = text("""
    SELECT CAST(e.dados->>'time' AS bigint) FROM athena.eventos e
    WHERE e.conversa_id = :conversa AND e.tipo = 'passo'
      AND e.dados->>'acao' = 'reclassificar'
      AND (e.dados->>'fila' = CAST(:id AS text)
           OR e.dados->'fila' IN (SELECT a.dados->'fila' FROM athena.eventos a
                                  WHERE a.conversa_id = :conversa AND a.tipo = 'passo'
                                    AND a.dados->>'acao' = 'agrupada'
                                    AND a.dados->>'atendidaPela' = CAST(:id AS text)))
    ORDER BY e.id DESC
    LIMIT 1
""")
HERDADAS = text("""
    SELECT DISTINCT CAST(e.dados->>'fila' AS bigint) FROM athena.eventos e
    WHERE e.conversa_id = :conversa AND e.tipo = 'passo' AND e.dados->>'acao' = 'agrupada'
      AND CAST(e.dados->>'atendidaPela' AS bigint) = ANY(CAST(:ids AS bigint[]))
    ORDER BY 1
""")
REIVINDICAR = text("""
    WITH lider AS (
        SELECT f.conversa_id, f.criado_em FROM athena.fila f
        WHERE f.estado = 'pendente' AND f.disponivel_em <= now()
          AND f.criado_em <= now() - make_interval(secs => :janela)
          AND f.caixa_id = ANY(CAST(:caixas AS bigint[]))
          AND NOT EXISTS (
              SELECT 1 FROM athena.fila o
              WHERE o.conversa_id = f.conversa_id AND o.estado IN ('pendente', 'executando')
                AND (o.estado = 'executando' OR o.mensagem_id < f.mensagem_id
                     OR o.disponivel_em <= now()
                        AND o.criado_em > now() - make_interval(secs => :janela)
                        AND o.criado_em <= f.criado_em + make_interval(secs => :janela)))
        ORDER BY f.disponivel_em, f.id
        LIMIT 1
        FOR UPDATE OF f SKIP LOCKED
    ), juntas AS (
        SELECT f.id, f.mensagem_id = max(f.mensagem_id) OVER () AS ultima
        FROM athena.fila f JOIN lider l USING (conversa_id)
        WHERE f.estado = 'pendente' AND f.disponivel_em <= now()
          AND f.criado_em <= now() - make_interval(secs => :janela)
          AND f.caixa_id = ANY(CAST(:caixas AS bigint[]))
          AND f.criado_em BETWEEN l.criado_em - make_interval(secs => :janela)
                              AND l.criado_em + make_interval(secs => :janela)
    ), agrupadas AS (
        UPDATE athena.fila f SET estado = 'concluida'
        FROM juntas j WHERE f.id = j.id AND NOT j.ultima
        RETURNING f.id
    )
    UPDATE athena.fila f
    SET estado = 'executando', tentativas = f.tentativas + 1, posse = gen_random_uuid(),
        posse_ate = now() + make_interval(secs => :posse)
    FROM juntas j WHERE f.id = j.id AND j.ultima
    RETURNING f.id, f.mensagem_id, f.conversa_id, f.caixa_id, f.tentativas, f.posse,
              ARRAY(SELECT a.id FROM agrupadas a ORDER BY a.id) AS agrupadas
""")
CONCLUIR = text("""
    UPDATE athena.fila
    SET estado = 'concluida', posse = NULL, posse_ate = NULL
    WHERE id = :id AND posse = :posse
    RETURNING id
""")
SOLTAR = text("""
    UPDATE athena.fila
    SET estado = 'pendente', tentativas = tentativas - 1, disponivel_em = now(),
        posse = NULL, posse_ate = NULL
    WHERE id = :id AND posse = :posse AND gravando_em IS NULL AND nota_em IS NULL
    RETURNING id
""")
ABRIR_GRAVACAO = text("""
    UPDATE athena.fila SET gravando_em = now()
    WHERE id = :id AND posse = :posse AND gravando_em IS NULL AND nota_em IS NULL
    RETURNING id
""")
FECHAR_GRAVACAO = text("""
    UPDATE athena.fila SET gravando_em = NULL, nota_em = CASE WHEN :gravou THEN now() END
    WHERE id = :id
""")


def devolucao(condicao: str) -> TextClause:
    return text(f"""
        UPDATE athena.fila
        SET estado = CASE
                WHEN nota_em IS NOT NULL THEN 'concluida'
                WHEN gravando_em IS NULL AND tentativas < :maximo THEN 'pendente'
                ELSE 'morta' END,
            disponivel_em = now() + make_interval(
                secs => COALESCE((CAST(:esperas AS int[]))[tentativas], 0)),
            posse = NULL, posse_ate = NULL, falha_passo = :passo, falha_erro = :erro
        WHERE {condicao}
        RETURNING id, mensagem_id, conversa_id, caixa_id, tentativas, posse, estado
    """)


DEVOLVER = devolucao("id = :id AND posse = :posse")
RECUPERAR = devolucao("estado = 'executando' AND id = ANY(CAST(:ids AS bigint[]))")


@dataclass(frozen=True)
class Item:
    id: int
    mensagem_id: int
    conversa_id: int
    caixa_id: int
    tentativas: int
    posse: UUID | None
    agrupadas: tuple[int, ...] = ()
    mensagens_agrupadas: tuple[int, ...] = ()
    time_pedido: int | None = None


def enfileirar(
    conexao: Connection, *, mensagem_id: int, conversa_id: int, caixa_id: int
) -> int | None:
    parametros = {"mensagem": mensagem_id, "conversa": conversa_id, "caixa": caixa_id}
    return conexao.execute(ENFILEIRAR, parametros).scalar_one_or_none()


def reclassificar(
    conexao: Connection, *, conversa_id: int, caixa_id: int, time: int, anterior: int | None = None
) -> int | None:
    parametros = {"conversa": conversa_id, "caixa": caixa_id, "time": time, "anterior": anterior}
    parametros["em_curso"] = TROCA_EM_CURSO_SEGUNDOS
    ultima = conexao.execute(ULTIMA_DO_CLIENTE, parametros).one_or_none()
    if ultima is None or conexao.execute(MESMO_TIME, parametros).scalar_one():
        return None
    if ultima.estado not in ("pendente", "executando"):
        conexao.execute(REABRIR, {"id": ultima.id})
    dados = RECLASSIFICAR | {"fila": ultima.id, "time": time}
    registrar(conexao, conversa_id, TipoEvento.PASSO, dados=dados)
    return ultima.id


def ja_classificada(engine: Engine, item: Item) -> bool:
    with engine.connect() as conexao:
        parametros = {"conversa": item.conversa_id, "id": item.id}
        return conexao.execute(JA_CLASSIFICADA, parametros).scalar_one()


def reivindicar(engine: Engine, caixas: Collection[int], janela: int = 0) -> Item | None:
    if not all(type(caixa) is int for caixa in caixas):
        raise TypeError("As caixas precisam ser números inteiros")
    if type(janela) is not int or janela < 0:
        raise ValueError("A janela do debounce precisa ser um inteiro a partir de zero")
    parametros = {"caixas": sorted(caixas), "posse": POSSE_SEGUNDOS, "janela": janela}
    try:
        with engine.begin() as conexao:
            linha = conexao.execute(REIVINDICAR, parametros).mappings().one_or_none()
            if linha is None:
                return None
            item = Item(**{**linha, "agrupadas": tuple(linha["agrupadas"])})
            grupo = {"conversa": item.conversa_id, "ids": list(item.agrupadas)}
            herdadas = conexao.execute(HERDADAS, grupo).scalars().all() if item.agrupadas else []
            for agrupada in (*item.agrupadas, *herdadas):
                dados = AGRUPADA | {"fila": agrupada, "atendidaPela": item.id}
                registrar(conexao, item.conversa_id, TipoEvento.PASSO, dados=dados)
            atendida = {"conversa": item.conversa_id, "id": item.id}
            mensagens = tuple(conexao.execute(MENSAGENS_AGRUPADAS, atendida).scalars())
            time = conexao.execute(TIME_PEDIDO, atendida).scalar_one_or_none()
    except IntegrityError as falha:
        if not isinstance(falha.orig, UniqueViolation):
            raise
        return None
    return replace(item, mensagens_agrupadas=mensagens, time_pedido=time)


def mudar(engine: Engine, comando: TextClause, item: Item) -> bool:
    with engine.begin() as conexao:
        feito = conexao.execute(comando, {"id": item.id, "posse": item.posse})
        return feito.scalar_one_or_none() is not None


def concluir(engine: Engine, item: Item) -> bool:
    parametros = {"id": item.id, "posse": item.posse}
    with engine.begin() as conexao:
        conexao.execute(TRAVAR_ITEM, parametros)
        durante = parametros | {"segundos": POSSE_SEGUNDOS}
        pedida = conexao.execute(PEDIDA_DURANTE, durante).scalar_one()
        if conexao.execute(CONCLUIR, parametros).scalar_one_or_none() is None:
            return False
        if pedida:
            conexao.execute(REABRIR, {"id": item.id})
        return True


def soltar(engine: Engine, item: Item) -> bool:
    return mudar(engine, SOLTAR, item)


def abrir_gravacao(engine: Engine, item: Item) -> bool:
    return mudar(engine, ABRIR_GRAVACAO, item)


def fechar_gravacao(engine: Engine, item: Item, gravou: bool) -> None:
    with engine.begin() as conexao:
        conexao.execute(FECHAR_GRAVACAO, {"id": item.id, "gravou": gravou})


def parametros_da_falha(passo: str, erro: str, maximo: int) -> dict[str, object]:
    if not all(isinstance(nome, str) and NOME_DE_FALHA.fullmatch(nome) for nome in (passo, erro)):
        raise ValueError("O passo e o erro da falha precisam ser só nomes")
    return {"passo": passo, "erro": erro, "maximo": maximo, "esperas": list(ESPERAS)}


def devolver(
    engine: Engine, item: Item, passo: str, erro: str, *, definitiva: bool = False
) -> Literal["pendente", "morta", "concluida"] | None:
    parametros = parametros_da_falha(passo, erro, 0 if definitiva else MAX_TENTATIVAS)
    parametros |= {"id": item.id, "posse": item.posse, "segundos": POSSE_SEGUNDOS}
    with engine.begin() as conexao:
        conexao.execute(TRAVAR_ITEM, parametros)
        pedida = conexao.execute(PEDIDA_DURANTE, parametros).scalar_one()
        linha = conexao.execute(DEVOLVER, parametros).one_or_none()
        if linha and pedida and not definitiva and linha.estado != "pendente":
            conexao.execute(REABRIR, {"id": item.id})
            return "pendente"
    return linha.estado if linha else None


def recuperar_vencidas(engine: Engine, passo: str, erro: str) -> list[Item]:
    parametros = parametros_da_falha(passo, erro, MAX_TENTATIVAS)
    with engine.begin() as conexao:
        vencidas = list(conexao.execute(TRAVAR_VENCIDAS).scalars())
        ler = {"ids": vencidas, "segundos": POSSE_SEGUNDOS}
        pedidas = set(conexao.execute(PEDIDAS_VENCIDAS, ler).scalars())
        recuperar = conexao.execute(RECUPERAR, parametros | {"ids": vencidas})
        linhas = [dict(linha) for linha in recuperar.mappings()]
        for pedida in pedidas:
            conexao.execute(REABRIR, {"id": pedida})
    mortas = [linha for linha in linhas if linha.pop("estado") == "morta"]
    return [Item(**linha) for linha in mortas if linha["id"] not in pedidas]
