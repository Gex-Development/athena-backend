import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from email.message import EmailMessage

from pydantic import AwareDatetime, BaseModel
from sqlalchemy import Connection, Engine, text

from athena.config.painel import ConfiguracaoInvalida, gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.correio import entregar
from athena.eventos.custo import LIMITAR, PRAZO_DA_TRAVA, TRAVAR, listar_conferencias
from athena.eventos.medidas import PASSO_DE_TESTE

logger = logging.getLogger("athena.alertas")

CHAVE_ALERTAS = "eventos.alertas"
JANELA = timedelta(minutes=15)
FALHAS_PARA_AVISAR = 3
INTERVALO_MINIMO = timedelta(hours=1)
MEMORIA = timedelta(days=2)
RESERVA = timedelta(minutes=4)
NUNCA = datetime.min.replace(tzinfo=UTC)
FECHAMENTO = time(23, 30)
FALHAS = text(r"""
    WITH falhas AS (
        SELECT id, em_utc, conversa_id, COALESCE(dados->'grave' = 'true'::jsonb, FALSE) AS grave,
               COALESCE(substring(dados->>'erro' FROM '^[A-Za-z_]{1,60}$'), 'desconhecido') AS erro,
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
           array_agg(DISTINCT erro) AS erros, array_agg(conversa_id ORDER BY em_utc DESC, id DESC)
               FILTER (WHERE conversa_id IS NOT NULL) AS conversas
    FROM rajadas WHERE nova AND (grave OR rajada) GROUP BY passo, grave ORDER BY passo, grave
""")

PARADAS = text("""
    SELECT r.conversa_id, max(r.id) AS id, min(r.em_utc) AS desde FROM athena.eventos r
    WHERE r.tipo = 'recebida' AND r.em_utc >= :desde AND r.em_utc < :ate
      AND NOT EXISTS (
          SELECT 1 FROM athena.eventos f
          WHERE f.conversa_id = r.conversa_id AND f.id > r.id
            AND (COALESCE(f.dados->'fila' = r.dados->'fila', TRUE)
                 OR f.dados->'fila' IN (
                     SELECT a.dados->'atendidaPela' FROM athena.eventos a
                     WHERE a.conversa_id = r.conversa_id AND a.tipo = 'passo'
                       AND a.dados->>'acao' = 'agrupada' AND a.dados->'fila' = r.dados->'fila'))
            AND (f.tipo IN ('barrada_flood', 'sugerida', 'enviada', 'devolvida_humano')
                 OR f.tipo = 'passo' AND f.dados->>'passo' = 'decisao'))
    GROUP BY 1 ORDER BY desde DESC
""")


@dataclass(frozen=True)
class Problema:
    chave: str
    descricao: str
    intervalo: timedelta = INTERVALO_MINIMO
    cobre: tuple[str, ...] = ()
    teste: bool = False


class EstadoAlertas(BaseModel):
    varridoAte: AwareDatetime
    enviados: dict[str, AwareDatetime] = {}
    erroDeEnvio: str | None = None
    enviandoDesde: AwareDatetime | None = None
    rodouEm: AwareDatetime | None = None


def ler_estado(banco: Engine | Connection, agora: datetime) -> EstadoAlertas:
    try:
        guardado = ler_configuracao(banco, CHAVE_ALERTAS, EstadoAlertas)
    except ConfiguracaoInvalida:
        logger.error("Estado dos alertas ilegível: recomeçando do zero")
        guardado = None
    return guardado or EstadoAlertas(varridoAte=agora)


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
            f"Erro: {', '.join(sorted(linha.erros))}. "
            f"Conversas: {exemplos(linha.conversas)}.",
            teste=linha.passo == PASSO_DE_TESTE,
        )
        for linha in conexao.execute(FALHAS, parametros)
    ]


def achar_paradas(
    conexao: Connection, desde: datetime, agora: datetime, avisos: dict
) -> list[Problema]:
    parametros = {"desde": min(desde, agora - timedelta(days=1)), "ate": agora - JANELA}
    todas = {f"parada:{x.conversa_id}:{x.id}": x for x in conexao.execute(PARADAS, parametros)}
    novas = {chave: x for chave, x in todas.items() if chave not in avisos}
    if not novas:
        return []
    texto = f"{len(novas)} conversa(s) sem desfecho há mais de 15 min, a mais antiga desde "
    texto += f"{min(x.desde for x in novas.values()).astimezone(UTC):%d/%m %H:%M} UTC. "
    texto += f"Conversas: {exemplos([x.conversa_id for x in novas.values()])}."
    return [Problema("paradas", texto, cobre=tuple(novas))]


def achar_divergencias(conexao: Connection, desde: datetime, agora: datetime) -> list[Problema]:
    ontem = agora.date() - timedelta(days=1)
    primeiro = min(desde.date(), ontem)
    try:
        conferencias = listar_conferencias(conexao, primeiro, ontem)
    except ConfiguracaoInvalida:
        texto = "As conferências de custo (eventos.fatura) estão ilegíveis: regrave ou apague."
        return [Problema("fatura", texto)]
    problemas = [
        Problema(
            f"fatura:{dia}",
            f"Custo de {dia:%d/%m} diverge: registrado US$ {c.registradoUsd:.2f} "
            f"({c.chamadasSemCusto} chamada(s) sem custo), OpenRouter US$ {c.openrouterUsd:.2f}, "
            f"conferido às {c.conferidoEm.astimezone(UTC):%H:%M} UTC.",
            MEMORIA,
        )
        for dia, c in conferencias.items()
        if not c.bate
    ]
    for dia in (primeiro + timedelta(days=n) for n in range((ontem - primeiro).days + 1)):
        ultima = conferencias[dia].conferidoEm.astimezone(UTC) if dia in conferencias else None
        if not ultima or ultima.time() < FECHAMENTO:
            visto = f"só até {ultima:%H:%M} UTC" if ultima else "nenhuma vez"
            aviso = f"Custo de {dia:%d/%m} conferido {visto}; veja se a rotina roda, a chave "
            aviso += 'da OpenRouter e os logs "Fatura do dia não conferida" e "conferir_fatura".'
            problemas.append(Problema(f"fatura:{dia}:incompleta", aviso, MEMORIA))
    return problemas


def montar(settings: Settings, problemas: list[Problema], para: set[str]) -> EmailMessage:
    mensagem = EmailMessage()
    mensagem["Subject"] = f"Athena: {len(problemas)} alerta(s)"
    mensagem["From"] = f"Athena · GEX <{settings.smtp_usuario}>"
    mensagem["To"] = ", ".join(sorted(para))
    mensagem.set_content("".join(f"- {p.descricao}\n" for p in problemas))
    return mensagem


def comunicar(settings: Settings, problemas: list[Problema], para: set[str]) -> str | None:
    logger.warning("Alertas: %s", ", ".join(p.chave for p in problemas))
    if not (para and settings.smtp_usuario):
        return "SemDestinatario"
    try:
        falha = entregar(settings, montar(settings, problemas, para))
    except Exception as erro:
        falha = type(erro).__name__
    if falha:
        logger.error("Alerta não enviado (%s)", falha)
    return falha


def reservar(
    engine: Engine, settings: Settings, rotina: bool = True
) -> tuple[datetime, list[Problema]]:
    with engine.begin() as conexao:
        conexao.execute(LIMITAR, {"prazo": PRAZO_DA_TRAVA})
        conexao.execute(TRAVAR, {"trava": CHAVE_ALERTAS})
        agora = datetime.now(UTC)
        estado = ler_estado(conexao, agora)
        if estado.enviandoDesde and abs(agora - estado.enviandoDesde) < RESERVA:
            return agora, []
        estado.rodouEm = agora if rotina else estado.rodouEm
        mais_antigo = agora - timedelta(days=settings.eventos_retencao_dias)
        estado.varridoAte = min(max(estado.varridoAte, mais_antigo), agora)
        avisos = {c: em for c, em in estado.enviados.items() if -RESERVA < agora - em < MEMORIA}
        estado.enviados, inicio = avisos, estado.varridoAte - JANELA
        achados = [
            *achar_falhas(conexao, estado.varridoAte, avisos),
            *achar_paradas(conexao, inicio, agora, avisos),
            *achar_divergencias(conexao, inicio, agora),
        ]
        vencidos = [p for p in achados if agora - avisos.get(p.chave, NUNCA) >= p.intervalo]
        problemas = [p for p in vencidos if p.teste is not rotina]
        estado.enviandoDesde = agora if problemas else None
        estado.varridoAte = estado.varridoAte if problemas or not rotina else agora
        gravar_configuracao(conexao, CHAVE_ALERTAS, estado, "rotina")
    return agora, problemas


def concluir(engine: Engine, agora: datetime, problemas: list[Problema], falha: str | None) -> None:
    with engine.begin() as conexao:
        conexao.execute(LIMITAR, {"prazo": PRAZO_DA_TRAVA})
        conexao.execute(TRAVAR, {"trava": CHAVE_ALERTAS})
        estado = ler_estado(conexao, agora)
        if estado.enviandoDesde != agora:
            return
        estado.enviandoDesde, estado.erroDeEnvio = None, falha
        if not falha:
            estado.varridoAte = estado.varridoAte if any(p.teste for p in problemas) else agora
            estado.enviados |= {c: agora for p in problemas for c in (p.chave, *p.cobre)}
        gravar_configuracao(conexao, CHAVE_ALERTAS, estado, "rotina")


def avisar(engine: Engine, settings: Settings, teste_para: str | None = None) -> None:
    agora, problemas = reservar(engine, settings, rotina=teste_para is None)
    if problemas:
        para = settings.emails_alerta if teste_para is None else {teste_para}
        concluir(engine, agora, problemas, comunicar(settings, problemas, para))
