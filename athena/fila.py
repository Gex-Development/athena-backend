import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from psycopg.errors import UniqueViolation
from sqlalchemy import Connection, Engine, TextClause, text
from sqlalchemy.exc import IntegrityError

POSSE_SEGUNDOS = 360
MAX_TENTATIVAS = 4
ESPERAS = (30, 120, 600)
NOME_DE_FALHA = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}")
ENFILEIRAR = text("""
    INSERT INTO athena.fila (mensagem_id, conversa_id, caixa_id)
    VALUES (:mensagem, :conversa, :caixa)
    ON CONFLICT (mensagem_id) DO NOTHING
    RETURNING id
""")
REIVINDICAR = text("""
    UPDATE athena.fila
    SET estado = 'executando', tentativas = tentativas + 1, posse = gen_random_uuid(),
        posse_ate = now() + make_interval(secs => :posse)
    WHERE id = (
        SELECT f.id FROM athena.fila f
        WHERE f.estado = 'pendente' AND f.disponivel_em <= now()
          AND f.caixa_id = ANY(CAST(:caixas AS bigint[]))
          AND NOT EXISTS (
              SELECT 1 FROM athena.fila o
              WHERE o.conversa_id = f.conversa_id AND o.estado IN ('pendente', 'executando')
                AND (o.estado = 'executando' OR o.mensagem_id < f.mensagem_id))
        ORDER BY f.disponivel_em, f.id
        LIMIT 1
        FOR UPDATE OF f SKIP LOCKED)
    RETURNING id, mensagem_id, conversa_id, caixa_id, tentativas, posse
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
RECUPERAR = devolucao("estado = 'executando' AND posse_ate < now()")


@dataclass(frozen=True)
class Item:
    id: int
    mensagem_id: int
    conversa_id: int
    caixa_id: int
    tentativas: int
    posse: UUID | None


def enfileirar(
    conexao: Connection, *, mensagem_id: int, conversa_id: int, caixa_id: int
) -> int | None:
    parametros = {"mensagem": mensagem_id, "conversa": conversa_id, "caixa": caixa_id}
    return conexao.execute(ENFILEIRAR, parametros).scalar_one_or_none()


def reivindicar(engine: Engine, caixas: Collection[int]) -> Item | None:
    if not all(type(caixa) is int for caixa in caixas):
        raise TypeError("As caixas precisam ser números inteiros")
    parametros = {"caixas": sorted(caixas), "posse": POSSE_SEGUNDOS}
    try:
        with engine.begin() as conexao:
            linha = conexao.execute(REIVINDICAR, parametros).mappings().one_or_none()
    except IntegrityError as falha:
        if not isinstance(falha.orig, UniqueViolation):
            raise
        return None
    return Item(**linha) if linha else None


def mudar(engine: Engine, comando: TextClause, item: Item) -> bool:
    with engine.begin() as conexao:
        feito = conexao.execute(comando, {"id": item.id, "posse": item.posse})
        return feito.scalar_one_or_none() is not None


def concluir(engine: Engine, item: Item) -> bool:
    return mudar(engine, CONCLUIR, item)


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
    parametros |= {"id": item.id, "posse": item.posse}
    with engine.begin() as conexao:
        linha = conexao.execute(DEVOLVER, parametros).one_or_none()
    return linha.estado if linha else None


def recuperar_vencidas(engine: Engine, passo: str, erro: str) -> list[Item]:
    parametros = parametros_da_falha(passo, erro, MAX_TENTATIVAS)
    with engine.begin() as conexao:
        linhas = [dict(linha) for linha in conexao.execute(RECUPERAR, parametros).mappings()]
    return [Item(**linha) for linha in linhas if linha.pop("estado") == "morta"]
