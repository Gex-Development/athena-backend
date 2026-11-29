from decimal import Decimal

from sqlalchemy import Engine, text

from athena.config.settings import Settings
from athena.eventos.medidas import CUSTO, SEM_CUSTO, inicio_do_dia_utc

ESTIMADO_SEM_CUSTO_USD = Decimal("0.01")
CONTATO = text(
    f"SELECT COALESCE(round(sum({CUSTO}), 9), 0) AS gasto, "
    f"COALESCE(sum({SEM_CUSTO}), 0) AS sem_custo FROM athena.eventos "
    "WHERE dados->>'contato' = :contato AND em_utc >= :inicio"
)


def teto_do_contato_estourou(engine: Engine, settings: Settings, contato_id: int) -> bool:
    parametros = {"contato": str(contato_id), "inicio": inicio_do_dia_utc()}
    with engine.connect() as conexao:
        gasto, sem_custo = conexao.execute(CONTATO, parametros).one()
    return gasto + sem_custo * ESTIMADO_SEM_CUSTO_USD >= settings.teto_contato_usd
