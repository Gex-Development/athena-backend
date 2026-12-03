import argparse
import csv
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TextIO

from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from athena.config.banco import get_engine
from athena.config.settings import get_settings
from athena.eventos.medidas import periodo
from athena.ferramentas.contratos import Confianca

SEMANA = timedelta(days=7)
SEMANAS_PADRAO = 8
FAIXAS = [faixa.value for faixa in Confianca]
INCERTAS = [Confianca.A_CONFIRMAR.value, Confianca.INDEFINIDO.value]
COLUNAS = (
    "semana",
    "conversaId",
    "lidaEmUtc",
    "faixa",
    "provavel",
    "versaoCatalogo",
    "leiturasIncertas",
    "motivoConferido",
)
CLASSIFICADAS = "athena.eventos WHERE tipo = 'classificada' AND em_utc >= :inicio AND em_utc < :fim"
LEVA = text(f"""
    SELECT DISTINCT ON (conversa_id) conversa_id AS "conversaId", em_utc AS "lidaEmUtc",
           dados->>'confianca' AS faixa, dados->>'provavel' AS provavel,
           versao_catalogo AS "versaoCatalogo",
           count(*) OVER (PARTITION BY conversa_id) AS "leiturasIncertas"
    FROM {CLASSIFICADAS} AND dados->>'confianca' = ANY(:incertas)
    ORDER BY conversa_id, em_utc DESC, id DESC
""")
SERIE = text(f"""
    SELECT date_trunc('week', em_utc AT TIME ZONE 'UTC')::date AS semana,
           count(*) FILTER (WHERE dados->>'confianca' = ANY(:faixas)) AS leituras,
           count(*) FILTER (WHERE dados->>'confianca' = ANY(:incertas)) AS incertas,
           count(*) FILTER (WHERE dados->>'confianca' IS NULL
               OR dados->>'confianca' <> ALL(:faixas)) AS "semFaixa"
    FROM {CLASSIFICADAS}
    GROUP BY 1
""")


class LeituraIncerta(BaseModel):
    conversaId: int
    lidaEmUtc: datetime
    faixa: str
    provavel: str | None
    versaoCatalogo: str | None
    leiturasIncertas: int


class Semana(BaseModel):
    semana: date
    leituras: int = 0
    incertas: int = 0
    semFaixa: int = 0

    @property
    def pct_incertas(self) -> float | None:
        return self.incertas / self.leituras if self.leituras else None


def inicio_da_semana(dia: date) -> datetime:
    segunda = dia - timedelta(days=dia.weekday())
    return datetime(segunda.year, segunda.month, segunda.day, tzinfo=UTC)


def montar_leva(engine: Engine, inicio: datetime) -> list[LeituraIncerta]:
    parametros = periodo(inicio, inicio + SEMANA) | {"incertas": INCERTAS}
    with engine.connect() as conexao:
        linhas = conexao.execute(LEVA, parametros).mappings()
        return [LeituraIncerta.model_validate(dict(linha)) for linha in linhas]


def medir_semanas(engine: Engine, primeira: datetime, ultima: datetime) -> list[Semana]:
    parametros = periodo(primeira, ultima + SEMANA) | {"faixas": FAIXAS, "incertas": INCERTAS}
    with engine.connect() as conexao:
        linhas = conexao.execute(SERIE, parametros).mappings()
        medidas = {linha["semana"]: Semana.model_validate(dict(linha)) for linha in linhas}
    quantas = (ultima - primeira) // SEMANA + 1
    dias = [(primeira + n * SEMANA).date() for n in range(quantas)]
    return [medidas.get(dia, Semana(semana=dia)) for dia in dias]


def escrever_leva(saida: TextIO, inicio: datetime, leva: Sequence[LeituraIncerta]) -> None:
    escritor = csv.writer(saida, lineterminator="\n")
    escritor.writerow(COLUNAS)
    for leitura in leva:
        escritor.writerow(
            (
                inicio.date().isoformat(),
                leitura.conversaId,
                leitura.lidaEmUtc.astimezone(UTC).isoformat(timespec="seconds"),
                leitura.faixa,
                leitura.provavel or "",
                leitura.versaoCatalogo or "",
                leitura.leiturasIncertas,
                "",
            )
        )


def resumir(semanas: Sequence[Semana], agora: datetime) -> list[str]:
    linhas = ["semana (UTC)  leituras  incertas  % incertas  sem faixa"]
    for semana in semanas:
        pct = semana.pct_incertas
        parte = "sem leitura" if pct is None else f"{pct:.1%}"
        aberta = inicio_da_semana(semana.semana) + SEMANA > agora
        linhas.append(
            f"{semana.semana.isoformat()}  {semana.leituras}  {semana.incertas}  {parte}"
            f"  {semana.semFaixa}{'  (semana em curso)' if aberta else ''}"
        )
    return linhas


def ler_argumentos(argumentos: Sequence[str] | None) -> argparse.Namespace:
    leitor = argparse.ArgumentParser(
        prog="python -m athena.eventos.leva",
        description="Monta a leva semanal das leituras incertas e mede o % por semana.",
    )
    leitor.add_argument("--semana", type=date.fromisoformat, help="um dia da semana, AAAA-MM-DD")
    leitor.add_argument("--semanas", type=int, default=SEMANAS_PADRAO, help="semanas medidas")
    return leitor.parse_args(argumentos)


def principal(argumentos: Sequence[str] | None = None, agora: datetime | None = None) -> int:
    pedido = ler_argumentos(argumentos)
    agora = (agora or datetime.now(UTC)).astimezone(UTC)
    atual = inicio_da_semana(agora.date())
    inicio = inicio_da_semana(pedido.semana) if pedido.semana else atual - SEMANA
    guarda = agora - timedelta(days=get_settings().eventos_retencao_dias)
    mais_velha = inicio_da_semana(guarda.date()) + SEMANA
    if pedido.semanas < 1:
        print("FALHOU  --semanas precisa ser 1 ou mais", file=sys.stderr)
        return 1
    if not mais_velha <= inicio <= atual:
        limites = f"{mais_velha.date().isoformat()} e {atual.date().isoformat()}"
        print(f"FALHOU  a semana precisa começar entre {limites}", file=sys.stderr)
        return 1
    primeira = max(inicio - (pedido.semanas - 1) * SEMANA, mais_velha)
    try:
        leva = montar_leva(get_engine(), inicio)
        semanas = medir_semanas(get_engine(), primeira, inicio)
    except SQLAlchemyError as falha:
        print(f"FALHOU  o banco não respondeu: {type(falha).__name__}", file=sys.stderr)
        return 1
    escrever_leva(sys.stdout, inicio, leva)
    avisos = resumir(semanas, agora)
    if len(semanas) < pedido.semanas:
        avisos.append(f"Só {len(semanas)} semana(s) cabem na guarda dos eventos.")
    dia = inicio.date().isoformat()
    avisos.append(f"Leva da semana de {dia}: {len(leva)} conversa(s) com leitura incerta")
    print(*avisos, sep="\n", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(principal())
