import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import Engine, Row, text
from sqlalchemy.exc import SQLAlchemyError

from athena.api.auth import erro, exigir_admin
from athena.config.banco import get_engine
from athena.conhecimento.padroes import secoes_do_arquivo

MAX_TITULO = 200
SEM_TABELA = frozenset({"42P01", "42703"})
SALVAS = text(
    "SELECT titulo, regra, alterado_por, alterado_em, apagada FROM athena.regras ORDER BY titulo"
)

logger = logging.getLogger("athena.conhecimento")
router = APIRouter(prefix="/v1/agente/regras", dependencies=[Depends(exigir_admin)])
Banco = Annotated[Engine, Depends(get_engine)]
Titulo = Annotated[str, Query(min_length=1, max_length=MAX_TITULO)]


class Regra(BaseModel):
    titulo: str
    texto: str
    alteradoPor: str | None
    alteradoEm: datetime | None
    apagada: bool


class ListaDeRegras(BaseModel):
    itens: list[Regra]


def regra_de(titulo: str, texto: str, linha: Row[Any] | None) -> Regra:
    if linha is None:
        return Regra(titulo=titulo, texto=texto, alteradoPor=None, alteradoEm=None, apagada=False)
    por, em, apagada = linha.alterado_por, linha.alterado_em, linha.apagada
    return Regra(titulo=titulo, texto=linha.regra, alteradoPor=por, alteradoEm=em, apagada=apagada)


def ler_itens(engine: Engine) -> list[Regra]:
    with engine.connect() as conexao:
        linhas = conexao.execute(SALVAS)
        salvas = {linha.titulo: linha for linha in linhas}
    do_arquivo = {secao.titulo: secao.texto for secao in secoes_do_arquivo()}
    titulos = [*do_arquivo, *(titulo for titulo in salvas if titulo not in do_arquivo)]
    return [regra_de(titulo, do_arquivo.get(titulo, ""), salvas.get(titulo)) for titulo in titulos]


def sem_tabela(falha: SQLAlchemyError) -> bool:
    return getattr(getattr(falha, "orig", None), "sqlstate", None) in SEM_TABELA


def do_banco(falha: SQLAlchemyError, nao_feito: str) -> HTTPException:
    if sem_tabela(falha):
        mensagem = f"Faltam as tabelas das regras no banco (migração), e {nao_feito}."
        return erro(503, f"{mensagem} Avise o responsável.", "sem_migracao")
    return erro(503, f"O banco não respondeu, e {nao_feito}. Tente de novo.", "indisponivel")


@contextmanager
def lendo() -> Iterator[None]:
    try:
        yield
    except SQLAlchemyError as falha:
        logger.error("As regras não foram lidas (%s)", type(falha).__name__)
        raise do_banco(falha, "as regras não foram lidas") from None


@router.get("")
def listar(engine: Banco) -> ListaDeRegras:
    with lendo():
        return ListaDeRegras(itens=ler_itens(engine))


@router.get("/item")
def ler(engine: Banco, titulo: Titulo) -> Regra:
    with lendo():
        itens = ler_itens(engine)
    item = next((item for item in itens if item.titulo == titulo), None)
    if item is None:
        raise erro(404, "Regra não encontrada.", "not_found")
    return item
