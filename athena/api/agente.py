from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, BeforeValidator
from sqlalchemy import Engine

from athena.api.auth import Usuario, erro, exigir_admin
from athena.config.banco import get_engine
from athena.config.painel import ConfiguracaoInvalida
from athena.eventos import medidas
from athena.eventos.custo import Conferencia, listar_conferencias
from athena.eventos.registro import Evento, TipoEvento, listar
from athena.ferramentas.contratos import Canal

router = APIRouter(prefix="/v1/agente")

POR_PAGINA = 50
MAIOR_PERIODO = timedelta(days=92)


class PaginaEventos(BaseModel):
    itens: list[Evento]
    proximoCursor: str | None


@router.get("/eventos")
def eventos(
    _: Annotated[Usuario, Depends(exigir_admin)],
    engine: Annotated[Engine, Depends(get_engine)],
    conversa: int | None = None,
    tipo: TipoEvento | None = None,
    de: datetime | None = None,
    cursor: Annotated[str | None, Query(pattern=r"^\d+$")] = None,
) -> PaginaEventos:
    itens = listar(
        engine,
        conversa_id=conversa,
        tipo=tipo,
        desde=de,
        antes_de_id=int(cursor) if cursor else None,
        limite=POR_PAGINA + 1,
    )
    pagina = itens[:POR_PAGINA]
    proximo = pagina[-1].id if len(itens) > POR_PAGINA else None
    return PaginaEventos(itens=pagina, proximoCursor=proximo)


def ler_dia(valor: str) -> date:
    dia = date.fromisoformat(valor)
    if dia.isoformat() != valor:
        raise ValueError
    return dia


Dia = Annotated[date, BeforeValidator(ler_dia)]


class Periodo(BaseModel):
    de: date
    ate: date


class ConferenciaDoDia(Conferencia):
    dia: date


class Indicadores(BaseModel):
    periodo: Periodo
    totais: medidas.Totais
    porDia: list[medidas.TotaisDoDia]
    porPasso: list[medidas.PassoMedido]
    conversasMaisCaras: list[medidas.CustoConversa]
    conferenciaDoCusto: list[ConferenciaDoDia] | None


def limites(de: date, ate: date) -> tuple[datetime, datetime]:
    fim = datetime.combine(ate, time.min, UTC) + timedelta(days=1)
    return datetime.combine(de, time.min, UTC), fim


def ler_conferencias(engine: Engine, de: date, ate: date) -> dict[date, Conferencia] | None:
    try:
        return listar_conferencias(engine, de, ate)
    except ConfiguracaoInvalida:
        return None


@router.get("/indicadores")
def indicadores(
    _: Annotated[Usuario, Depends(exigir_admin)],
    engine: Annotated[Engine, Depends(get_engine)],
    de: Dia,
    ate: Dia,
    canal: Canal | None = None,
) -> Indicadores:
    if not timedelta(0) <= ate - de < MAIOR_PERIODO or ate == date.max:
        raise erro(422, "Dados inválidos: o período vai de 1 a 92 dias.", "invalid_request")
    inicio, fim = limites(de, ate)
    filtro = canal.value if canal else None
    totais, por_dia = medidas.medir_totais(engine, inicio, fim, filtro)
    conferencias = ler_conferencias(engine, de, ate)
    conferidos = [ConferenciaDoDia(dia=dia, **dict(c)) for dia, c in (conferencias or {}).items()]
    return Indicadores(
        periodo=Periodo(de=de, ate=ate),
        totais=totais,
        porDia=por_dia,
        porPasso=medidas.medir_passos(engine, inicio, fim, filtro),
        conversasMaisCaras=medidas.conversas_mais_caras(engine, inicio, fim, filtro),
        conferenciaDoCusto=None if conferencias is None else conferidos,
    )
