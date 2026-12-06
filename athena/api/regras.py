import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Any

import httpx
from agno.knowledge.knowledge import Knowledge
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Engine, Row, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from athena.api.auth import Usuario, erro, exigir_admin
from athena.config.banco import get_engine
from athena.config.settings import Settings, get_settings
from athena.conhecimento.base import ESQUEMA, TABELA_DE_VETORES, EmbedderOpenRouter, montar_base
from athena.conhecimento.carga import SecaoNaoGravada
from athena.conhecimento.edicao import (
    MAX_CARACTERES,
    MAX_TITULO,
    RegraApagada,
    RegraInvalida,
    RegraNaoEncontrada,
    TituloParecido,
    apagar_regra,
    restaurar_regra,
    salvar_regra,
)
from athena.conhecimento.padroes import EtiquetasInvalidas, limpar_titulo, secoes_do_arquivo
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.ia.openrouter import ErroBloqueante, ErroChave, ErroModelo
from athena.sensor.catalogo import VERSAO_CATALOGO, CatalogoInvalido

SEM_TABELA = frozenset({"42P01", "42703"})
NAO_FEITO = {
    "editar": "a regra não foi salva",
    "apagar": "a regra não foi apagada",
    "restaurar": "a regra não foi restaurada",
}
SALVAS = text(
    "SELECT titulo, regra, alterado_por, alterado_em, apagada FROM athena.regras ORDER BY titulo"
)

logger = logging.getLogger("athena.conhecimento")
router = APIRouter(prefix="/v1/agente/regras", dependencies=[Depends(exigir_admin)])
Admin = Annotated[Usuario, Depends(exigir_admin)]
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


class PedidoDeRegra(BaseModel):
    titulo: str = Field(min_length=1, max_length=MAX_TITULO)
    texto: str = Field(min_length=1, max_length=MAX_CARACTERES)


class PedidoDeTitulo(BaseModel):
    titulo: str = Field(min_length=1, max_length=MAX_TITULO)


class RegraSalva(BaseModel):
    titulo: str
    alterada: bool


def http_do_embedding() -> httpx.Client | None:
    return None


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


def base_carregada(
    engine: Engine,
    settings: Settings,
    cliente: httpx.Client | None,
    medicao: Medicao,
    falhas: list[ErroModelo],
) -> Knowledge | None:
    if not inspect(engine).has_table(TABELA_DE_VETORES, schema=ESQUEMA):
        return None
    embedder = EmbedderOpenRouter(
        chave=settings.openrouter_api_key,
        cliente=cliente,
        ao_gastar=medicao.somar_ia,
        ao_falhar=falhas.append,
    )
    return montar_base(engine, embedder)


def sem_tabela(falha: SQLAlchemyError) -> bool:
    return getattr(getattr(falha, "orig", None), "sqlstate", None) in SEM_TABELA


def do_banco(falha: SQLAlchemyError, nao_feito: str) -> HTTPException:
    if sem_tabela(falha):
        mensagem = f"Faltam as tabelas das regras no banco (migração), e {nao_feito}."
        return erro(503, f"{mensagem} Avise o responsável.", "sem_migracao")
    return erro(503, f"O banco não respondeu, e {nao_feito}. Tente de novo.", "indisponivel")


def da_base(chave: str | None, falhas: list[ErroModelo], acao: str) -> HTTPException:
    nao_feito = NAO_FEITO[acao]
    if not (chave or "").strip():
        mensagem = f"Falta a chave do OpenRouter para a base de conhecimento, e {nao_feito}."
        return erro(503, f"{mensagem} Avise o responsável.", "base_indisponivel")
    if any(isinstance(falha, (ErroBloqueante, ErroChave)) for falha in falhas):
        mensagem = "A base de conhecimento está sem saldo, sem ZDR ou sem chave válida"
        mensagem = f"{mensagem}, e {nao_feito}. Avise o responsável."
        return erro(503, mensagem, "base_indisponivel")
    mensagem = f"A base de conhecimento recusou a mudança, e {nao_feito}. Tente de novo."
    return erro(502, mensagem, "base_recusou")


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


def mudar(
    engine: Engine,
    settings: Settings,
    cliente: httpx.Client | None,
    fazer: Callable[[Knowledge | None], bool],
    acao: str,
) -> bool:
    medicao = Medicao(passo=Passo.CONHECIMENTO, versao_catalogo=VERSAO_CATALOGO, conversa_id=None)
    servidor, nao_feito = False, NAO_FEITO[acao]
    falhas: list[ErroModelo] = []
    try:
        with medicao:
            return fazer(base_carregada(engine, settings, cliente, medicao, falhas))
    except RegraInvalida as falha:
        raise erro(422, f"Dados inválidos: {falha}.", "invalid_request") from None
    except RegraNaoEncontrada:
        raise erro(404, "Regra não encontrada.", "not_found") from None
    except TituloParecido as falha:
        mensagem = f'Já existe a regra "{falha.existente}". Use o título como está na lista.'
        raise erro(409, mensagem, "titulo_parecido") from None
    except RegraApagada:
        mensagem = "A regra está apagada. Restaure a regra antes de editar."
        raise erro(409, mensagem, "regra_apagada") from None
    except SecaoNaoGravada as falha:
        servidor = True
        logger.warning("A base de conhecimento recusou a regra: %s", falha)
        raise da_base(settings.openrouter_api_key, falhas, acao) from None
    except EtiquetasInvalidas:
        servidor = True
        logger.error("As etiquetas das seções estão inválidas")
        mensagem = f"As etiquetas das seções estão inválidas, e {nao_feito}."
        mensagem = f"{mensagem} Avise o responsável."
        raise erro(503, mensagem, "etiquetas_invalidas") from None
    except CatalogoInvalido:
        servidor = True
        logger.error("O catálogo de motivos está inválido")
        mensagem = f"O catálogo de motivos está inválido, e {nao_feito}. Avise o responsável."
        raise erro(503, mensagem, "catalogo_invalido") from None
    except SQLAlchemyError as falha:
        servidor = True
        logger.error("A mudança na regra falhou no banco (%s)", type(falha).__name__)
        raise do_banco(falha, nao_feito) from None
    finally:
        if medicao.chamadas_ia or servidor:
            dados = {"acao": acao, "embeddings": medicao.chamadas_ia}
            medicao.dados = medicao.dados | dados
            gravar_medicao(engine, medicao)


@router.put("/item")
def salvar(
    admin: Admin,
    engine: Banco,
    settings: Annotated[Settings, Depends(get_settings)],
    cliente: Annotated[httpx.Client | None, Depends(http_do_embedding)],
    pedido: PedidoDeRegra,
) -> RegraSalva:
    nome = limpar_titulo(pedido.titulo)

    def fazer(base: Knowledge | None) -> bool:
        return salvar_regra(engine, pedido.titulo, pedido.texto, admin.email, base)

    alterada = mudar(engine, settings, cliente, fazer, "editar")
    return RegraSalva(titulo=nome, alterada=alterada)


@router.delete("/item")
def apagar(
    admin: Admin,
    engine: Banco,
    settings: Annotated[Settings, Depends(get_settings)],
    cliente: Annotated[httpx.Client | None, Depends(http_do_embedding)],
    titulo: Titulo,
) -> RegraSalva:
    def fazer(base: Knowledge | None) -> bool:
        return apagar_regra(engine, titulo, admin.email, base)

    alterada = mudar(engine, settings, cliente, fazer, "apagar")
    return RegraSalva(titulo=limpar_titulo(titulo), alterada=alterada)


@router.post("/restaurar")
def restaurar(
    admin: Admin,
    engine: Banco,
    settings: Annotated[Settings, Depends(get_settings)],
    cliente: Annotated[httpx.Client | None, Depends(http_do_embedding)],
    pedido: PedidoDeTitulo,
) -> RegraSalva:
    def fazer(base: Knowledge | None) -> bool:
        return restaurar_regra(engine, pedido.titulo, admin.email, base)

    alterada = mudar(engine, settings, cliente, fazer, "restaurar")
    return RegraSalva(titulo=limpar_titulo(pedido.titulo), alterada=alterada)
