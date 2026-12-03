import hashlib
import logging
from datetime import UTC, date, datetime, timedelta
from html import escape
from secrets import compare_digest
from string import Template
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, Form, Header
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import Engine, text

from athena.api.agente import ler_conferencias, limites
from athena.api.auth import Usuario, erro, exigir_admin
from athena.config.banco import get_engine
from athena.config.painel import ConfiguracaoInvalida, ler_configuracao
from athena.config.settings import Settings, get_settings
from athena.eventos import medidas
from athena.eventos.alertas import CHAVE_ALERTAS, FECHAMENTO, MEMORIA, EstadoAlertas, avisar
from athena.eventos.custo import Conferencia
from athena.eventos.registro import TipoEvento, registrar

logger = logging.getLogger("athena.alertas")
router = APIRouter(prefix="/v1/agente", dependencies=[Depends(exigir_admin)])

CABECALHOS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
}
ILEGIVEL = '<p class="ruim">As conferências de custo guardadas estão ilegíveis.</p>'
DIAS = 14
PARADA = timedelta(minutes=15)
TESTE = {"passo": medidas.PASSO_DE_TESTE, "erro": "TesteDeAlerta", "grave": True}
TENTAR = text("SELECT pg_try_advisory_xact_lock(hashtext('painel.teste_alerta'))")
RECENTE = text(
    "SELECT 1 FROM athena.eventos WHERE tipo = 'falhou' AND dados->>'passo' = :passo "
    "AND em_utc > now() - interval '1 minute'"
)
BOTAO = (
    "<section><h2>Testar Alerta</h2><p>Grava uma falha de teste, que não conta nos indicadores, e "
    "envia o alerta só para o seu e-mail logo depois. Vale um clique por minuto, e o mesmo alerta "
    "só sai de novo depois de uma hora.</p>"
    '<form method="post" action="/v1/agente/painel/teste-alerta">'
    '<input type="hidden" name="token" value="{}"><button>Testar Alerta</button></form></section>'
)
PARCIAL = ' <span class="ruim">(dia incompleto)</span>'
PAGINA = Template("""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light"><meta http-equiv="refresh" content="60">
<title>Painel da Athena</title><style>
:root{--pagina:#000;--card:#131417;--borda:#26272d;--linha:#1b1c20;--texto:#f4f4f5;
--texto-2:#a1a1aa;--link:#7fc3ef;--ruim:#fb7185;--bom:#4ade80;--acao:#1e6fd9;
--topo:linear-gradient(180deg,#030a1a 0%,#07204a 34%,#0a2352 52%,#040c1c 80%,#000 100%)}
@media (prefers-color-scheme:light){:root{--pagina:#e6eaf1;--card:#fff;--borda:#d0d7e1;
--linha:#e9edf3;--texto:#0b1526;--texto-2:#4b5669;--link:#1a5fc0;--ruim:#be123c;--bom:#047857;
--topo:linear-gradient(180deg,#071a3a 0%,#0b2654 45%,#12387a 100%)}}
*{box-sizing:border-box}body{margin:0;background:var(--pagina);color:var(--texto);
font:13px/1.5 Geist,Inter,system-ui,sans-serif;font-variant-numeric:tabular-nums}
header{background:var(--topo);color:#fff;padding:28px 16px 36px;text-align:center}
h1{font-size:36px;font-weight:500;letter-spacing:-.03em;margin:0}header p{margin:4px 0 0;
color:rgba(255,255,255,.78)}main{max-width:1100px;margin:0 auto;padding:16px;display:grid;gap:16px}
section,.cards div{background:var(--card);border:1px solid var(--borda);border-radius:18px;
padding:16px 20px;min-width:0;overflow-x:auto}h2{font-size:16px;font-weight:600;margin:0 0 8px}
.cards{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.cards span{display:block;color:var(--texto-2);font-size:12px}.cards b{font-size:21px;
font-weight:600}table{width:100%;border-collapse:collapse;font-size:12px}th{color:var(--texto-2);
font-size:10.5px}th,td{padding:4px;text-align:right;border-bottom:1px solid var(--linha)}
th:first-child,td:first-child{text-align:left}a{color:var(--link)}p{margin:0 0 8px}
.ruim{color:var(--ruim)}.bom{color:var(--bom)}
button{height:36px;padding:0 16px;border:0;border-radius:10px;background:var(--acao);color:#fff;
font:inherit;font-weight:500;cursor:pointer}</style></head><body>
<header><h1>Painel da Athena</h1><p>Dia em UTC, que vira às 21h de Brasília.
Atualizado em $agora UTC.</p></header><main>$corpo</main></body></html>""")


def numero(valor: float | None, casas: int = 0) -> str:
    if valor is None:
        return "—"
    return f"{valor:,.{casas}f}".replace(",", "x").replace(".", ",").replace("x", ".")


def dolar(valor: float | None, casas: int = 2) -> str:
    return "—" if valor is None else f"US$ {numero(valor, casas)}"


def tabela(titulo: str, colunas: list[str], linhas: list[list[str]]) -> str:
    if not linhas:
        return f"<section><h2>{titulo}</h2><p>Sem dado no período.</p></section>"
    cabeca = "".join(f"<th>{coluna}</th>" for coluna in colunas)
    corpo = "".join(f"<tr>{''.join(f'<td>{c}</td>' for c in linha)}</tr>" for linha in linhas)
    return (
        f"<section><h2>{titulo}</h2><table><thead><tr>{cabeca}</tr></thead>"
        f"<tbody>{corpo}</tbody></table></section>"
    )


def resumo(hoje: medidas.Totais, conferida: Conferencia | None) -> str:
    hora = f" às {conferida.conferidoEm.astimezone(UTC):%H:%M} UTC" if conferida else ""
    itens = {
        "Conversas Hoje": numero(hoje.conversas),
        "Falhas Hoje": numero(hoje.falhas),
        "Devolvidas ao Humano": numero(hoje.devolvidasHumano),
        "Latência p95 (s)": numero(hoje.latenciaP95Seg, 1),
        "Custo Registrado": dolar(hoje.custoIaUsd),
        f"Custo no OpenRouter{hora}": dolar(conferida.openrouterUsd if conferida else None),
        "Chamadas sem Custo": numero(hoje.chamadasSemCusto),
    }
    caixas = "".join(f"<div><span>{n}</span><b>{v}</b></div>" for n, v in itens.items())
    return f'<div class="cards">{caixas}</div>'


def por_passo(passos: list[medidas.PassoMedido]) -> str:
    linhas = [
        [escape(p.passo), *map(numero, (p.execucoes, p.falhas, p.p50Ms, p.p95Ms))] for p in passos
    ]
    colunas = ["Passo", "Execuções", "Falhas", "p50 (ms, sem falhas)", "p95 (ms, sem falhas)"]
    return tabela("Tempo de Cada Passo, Ontem e Hoje", colunas, linhas)


def situacao(dia: date, hoje: date, conferida: Conferencia | None) -> str:
    if not conferida:
        return "Não conferido" if dia == hoje else '<span class="ruim">Não conferido</span>'
    classe, nome = ("bom", "Bate") if conferida.bate else ("ruim", "Diverge")
    hora = conferida.conferidoEm.astimezone(UTC)
    parcial = dia < hoje and hora.time() < FECHAMENTO
    return f'<span class="{classe}">{nome}</span> às {hora:%H:%M}' + PARCIAL * parcial


def por_dia(
    totais: list[medidas.TotaisDoDia], conferencias: dict[date, Conferencia] | None, hoje: date
) -> str:
    linhas = []
    registrados, conferidas = {total.dia: total for total in totais}, conferencias or {}
    for dia in (hoje - timedelta(days=n) for n in range(DIAS)):
        total, conferida = registrados.get(dia), conferidas.get(dia)
        gasto, sem_custo = (total.custoIaUsd, total.chamadasSemCusto) if total else (0, 0)
        linha = [f"{dia:%d/%m/%Y}", dolar(gasto), numero(sem_custo)]
        if conferida:
            linha += [dolar(conferida.registradoUsd), numero(conferida.chamadasSemCusto)]
            linha.append(dolar(conferida.openrouterUsd))
        else:
            linha += ["—"] * 3
        linhas.append([*linha, situacao(dia, hoje, conferida)])
    colunas = ["Dia", "Registrado no Dia", "Sem Custo no Dia", "Registrado na Conferência"]
    colunas += ["Sem Custo na Conferência", "OpenRouter", "Conferência (UTC)"]
    return tabela("Custo de IA por Dia", colunas, linhas)


def por_conversa(caras: list[medidas.CustoConversa]) -> str:
    link = '<a href="/v1/agente/eventos?conversa={0}">{0}</a>'
    linhas = [[link.format(c.conversaId), dolar(c.custoIaUsd, 4)] for c in caras]
    return tabela("Até 20 Conversas Mais Caras Hoje", ["Conversa", "Custo de IA"], linhas)


def situacao_dos_alertas(engine: Engine, agora: datetime) -> tuple[EstadoAlertas | None, str]:
    try:
        estado = ler_configuracao(engine, CHAVE_ALERTAS, EstadoAlertas)
    except ConfiguracaoInvalida:
        return None, '<p class="ruim">O estado dos alertas (eventos.alertas) está ilegível.</p>'
    if not (estado and estado.rodouEm):
        return estado, '<p class="ruim">A rotina de alertas ainda não rodou.</p>'
    rodou = estado.rodouEm.astimezone(UTC)
    if agora - rodou > PARADA:
        return (
            estado,
            f'<p class="ruim">A rotina de alertas não roda desde {rodou:%d/%m %H:%M} UTC.</p>',
        )
    return estado, f"<p>Última varredura em {rodou:%d/%m %H:%M} UTC.</p>"


def alertas(engine: Engine, agora: datetime) -> str:
    estado, aviso = situacao_dos_alertas(engine, agora)
    enviados = estado.enviados if estado else {}
    recentes = sorted((em, c) for c, em in enviados.items() if agora - em < MEMORIA)
    linhas = [[escape(c), f"{em.astimezone(UTC):%d/%m/%Y %H:%M}"] for em, c in reversed(recentes)]
    if estado and estado.erroDeEnvio:
        aviso += (
            f'<p class="ruim">O último alerta não foi enviado ({escape(estado.erroDeEnvio)}).</p>'
        )
    quadro = tabela("Alertas Enviados nos Últimos 2 Dias", ["Alerta", "Enviado em (UTC)"], linhas)
    return aviso + quadro


def ficha(sessao: str) -> str:
    return hashlib.sha256(f"painel:{sessao}".encode()).hexdigest()


def montar_pagina(engine: Engine, agora: datetime, sessao: str) -> str:
    hoje = agora.date()
    inicio = hoje - timedelta(days=DIAS - 1)
    totais, _ = medidas.medir_totais(engine, *limites(hoje, hoje))
    _, dias = medidas.medir_totais(engine, *limites(inicio, hoje))
    conferencias = ler_conferencias(engine, inicio, hoje)
    corpo = [
        ILEGIVEL * (conferencias is None),
        resumo(totais, (conferencias or {}).get(hoje)),
        por_passo(medidas.medir_passos(engine, *limites(hoje - timedelta(days=1), hoje))),
        por_dia(dias, conferencias, hoje),
        por_conversa(medidas.conversas_mais_caras(engine, *limites(hoje, hoje))),
        alertas(engine, agora),
        BOTAO.format(ficha(sessao)),
    ]
    return PAGINA.substitute(agora=f"{agora:%d/%m/%Y %H:%M}", corpo="".join(corpo))


@router.get("/painel", response_class=HTMLResponse)
def painel(
    engine: Annotated[Engine, Depends(get_engine)], athena_sessao: Annotated[str, Cookie()] = ""
) -> HTMLResponse:
    pagina = montar_pagina(engine, datetime.now(UTC), athena_sessao)
    return HTMLResponse(pagina, headers=CABECALHOS)


def avisar_agora(engine: Engine, settings: Settings, email: str) -> None:
    try:
        avisar(engine, settings, teste_para=email)
    except Exception as falha:
        logger.error("Teste de alerta não rodou (%s)", type(falha).__name__)


@router.post("/painel/teste-alerta", status_code=303, response_class=RedirectResponse)
def testar_alerta(
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    tarefas: BackgroundTasks,
    usuario: Annotated[Usuario, Depends(exigir_admin)],
    token: Annotated[str, Form()] = "",
    athena_sessao: Annotated[str, Cookie()] = "",
    sec_fetch_site: Annotated[str, Header()] = "same-origin",
) -> RedirectResponse:
    valido = compare_digest(token.encode(), ficha(athena_sessao).encode())
    if not valido or sec_fetch_site not in ("same-origin", "none"):
        raise erro(403, "Pedido recusado: abra o painel de novo e clique no botão.", "forbidden")
    with engine.begin() as conexao:
        livre = conexao.execute(TENTAR).scalar_one()
        if livre and not conexao.execute(RECENTE, {"passo": medidas.PASSO_DE_TESTE}).first():
            registrar(conexao, None, TipoEvento.FALHOU, dados=TESTE)
            tarefas.add_task(avisar_agora, engine, settings, usuario.email)
    return RedirectResponse("/v1/agente/painel", status_code=303)
