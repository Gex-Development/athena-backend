import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import Connection, Engine, text

from athena.config.painel import gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.correio import entregar
from athena.eventos.custo import TRAVAR

logger = logging.getLogger("athena.alertas")

CHAVE_ALERTAS = "eventos.alertas"
JANELA = timedelta(minutes=15)
FALHAS_PARA_AVISAR = 3
INTERVALO_MINIMO = timedelta(hours=1)
MEMORIA = timedelta(days=2)
NUNCA = datetime.min.replace(tzinfo=UTC)
CODIGO = re.compile(r"[A-Za-z_]{1,60}")
FALHAS = text(r"""
    WITH falhas AS (
        SELECT id, em_utc, conversa_id, COALESCE(dados->>'erro', 'desconhecido') AS erro,
               COALESCE(dados->'grave' = 'true'::jsonb, FALSE) AS grave,
               COALESCE(substring(COALESCE(dados->>'passo', 'sem_passo') FROM '^[A-Za-z_]{1,60}$'),
                        'desconhecido') AS passo
        FROM athena.eventos
        WHERE tipo = 'falhou' AND em_utc >= :desde
    ), medidas AS (
        SELECT *, em_utc - lag(em_utc, :anteriores) OVER ordem <= :janela AS seguidas,
               em_utc > COALESCE(CAST(CAST(:avisados AS jsonb) ->> ('falha\:' || passo
                   || CASE WHEN grave THEN '\:grave' ELSE '' END) AS timestamptz), :corte) AS nova
        FROM falhas WINDOW ordem AS (PARTITION BY passo, grave ORDER BY em_utc, id)
    ), rajadas AS (
        SELECT *, bool_or(seguidas) OVER (ordem ROWS BETWEEN CURRENT ROW AND :anteriores FOLLOWING)
                  AS rajada
        FROM medidas WINDOW ordem AS (PARTITION BY passo, grave ORDER BY em_utc, id)
    )
    SELECT passo, grave, count(*) AS total, min(em_utc) AS primeira,
           array_agg(DISTINCT erro) AS erros,
           array_agg(conversa_id ORDER BY em_utc DESC, id DESC)
               FILTER (WHERE conversa_id IS NOT NULL) AS conversas
    FROM rajadas WHERE nova AND (grave OR rajada) GROUP BY passo, grave
    ORDER BY passo, grave
""")


@dataclass(frozen=True)
class Problema:
    chave: str
    descricao: str


class EstadoAlertas(BaseModel):
    varridoAte: AwareDatetime
    enviados: dict[str, AwareDatetime] = {}
    erroDeEnvio: str | None = None
    enviandoDesde: AwareDatetime | None = None


def ler_estado(banco: Engine | Connection, agora: datetime) -> EstadoAlertas:
    guardado = ler_configuracao(banco, CHAVE_ALERTAS, EstadoAlertas)
    return guardado or EstadoAlertas(varridoAte=agora)


def limpar(valor: str) -> str:
    return valor if CODIGO.fullmatch(valor) else "desconhecido"


def exemplos(conversas: list[int] | None) -> str:
    todas = list(dict.fromkeys(conversas or [])) or ["nenhuma"]
    return ", ".join(map(str, todas[:5])) + f" e mais {len(todas) - 5}" * (len(todas) > 5)


def achar_falhas(conexao: Connection, varrido: datetime, avisos: dict) -> list[Problema]:
    corte, avisados = varrido - JANELA, json.dumps(avisos, default=str)
    desde = min([corte, *(em for chave, em in avisos.items() if chave.startswith("falha:"))])
    parametros = {"desde": desde - JANELA, "corte": corte, "janela": JANELA, "avisados": avisados}
    parametros["anteriores"] = FALHAS_PARA_AVISAR - 1
    return [
        Problema(
            f"falha:{linha.passo}" + ":grave" * linha.grave,
            f"Passo {linha.passo}: {linha.total} falha(s){' grave(s)' * linha.grave} "
            f"desde {linha.primeira.astimezone(UTC):%d/%m %H:%M} UTC. "
            f"Erro: {', '.join(sorted({limpar(e) for e in linha.erros}))}. "
            f"Conversas: {exemplos(linha.conversas)}.",
        )
        for linha in conexao.execute(FALHAS, parametros)
    ]


def montar(settings: Settings, problemas: list[Problema]) -> EmailMessage:
    mensagem = EmailMessage()
    mensagem["Subject"] = f"Athena: {len(problemas)} alerta(s)"
    mensagem["From"] = f"Athena · GEX <{settings.smtp_usuario}>"
    mensagem["To"] = ", ".join(sorted(settings.emails_admin))
    mensagem.set_content("".join(f"- {p.descricao}\n" for p in problemas))
    return mensagem


def comunicar(settings: Settings, problemas: list[Problema]) -> str | None:
    logger.warning("Alertas: %s", ", ".join(p.chave for p in problemas))
    if not (settings.emails_admin and settings.smtp_usuario):
        return "SemDestinatario"
    falha = entregar(settings, montar(settings, problemas))
    if falha:
        logger.error("Alerta não enviado (%s)", falha)
    return falha


def reservar(engine: Engine) -> tuple[datetime, list[Problema]]:
    with engine.begin() as conexao:
        conexao.execute(TRAVAR, {"trava": CHAVE_ALERTAS})
        agora = datetime.now(UTC)
        estado = ler_estado(conexao, agora)
        if estado.enviandoDesde:
            return agora, []
        avisos = {c: em for c, em in estado.enviados.items() if agora - em < MEMORIA}
        estado.enviados = avisos
        achados = achar_falhas(conexao, estado.varridoAte, avisos)
        problemas = [p for p in achados if agora - avisos.get(p.chave, NUNCA) >= INTERVALO_MINIMO]
        estado.enviandoDesde = agora if problemas else None
        estado.varridoAte = estado.varridoAte if problemas else agora
        gravar_configuracao(conexao, CHAVE_ALERTAS, estado, "rotina")
    return agora, problemas


def concluir(engine: Engine, agora: datetime, problemas: list[Problema], falha: str | None) -> None:
    with engine.begin() as conexao:
        conexao.execute(TRAVAR, {"trava": CHAVE_ALERTAS})
        estado = ler_estado(conexao, agora)
        if estado.enviandoDesde != agora:
            return
        estado.enviandoDesde, estado.erroDeEnvio = None, falha
        if not falha:
            estado.varridoAte = agora
            estado.enviados |= {p.chave: agora for p in problemas}
        gravar_configuracao(conexao, CHAVE_ALERTAS, estado, "rotina")


def avisar(engine: Engine, settings: Settings) -> None:
    agora, problemas = reservar(engine)
    if problemas:
        concluir(engine, agora, problemas, comunicar(settings, problemas))
