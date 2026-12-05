from typing import Literal

from agno.run.base import RunStatus
from agno.workflow import Workflow

from athena.agentes.etapas import Etapas, Portas
from athena.agentes.modelos import Avaliacao, Decisao, Entrada, Rascunho, SaidaGuarda, SaidaOferta
from athena.agentes.passo import Etapa, Execucao, FalhaDoPasso, Resumo
from athena.eventos.medicao import Passo
from athena.eventos.registro import TipoEvento
from athena.ferramentas.contratos import SaidaChecagem, SaidaConhecimento

type Resultado = Literal["barrada", "sugerida", "devolvida_humano", "sem_mudanca"]
DEVOLVIDAS_NA_GUARDA = ("teto_custo", "celula_48h")


def resumo_guarda(saida: SaidaGuarda) -> Resumo:
    dados = saida.model_dump(include={"original", "duplicado_sem_checagem"}, exclude_none=True)
    if not saida.barrada:
        return TipoEvento.PASSO, dados
    devolvida = saida.motivo in DEVOLVIDAS_NA_GUARDA
    tipo = TipoEvento.DEVOLVIDA_HUMANO if devolvida else TipoEvento.BARRADA_FLOOD
    return tipo, dados | {"motivo": saida.motivo}


def resumo_risco(saida: Avaliacao) -> Resumo:
    risco = saida.risco
    dados = {"celula": risco.celula.value, "prioridade": risco.prioridade.value}
    dados |= {"fatores": risco.fatores, "semLeitura": risco.sem_leitura}
    return TipoEvento.PASSO, dados | {"risco": risco.score, "irritacao": saida.irritacao}


def resumo_conhecimento(saida: SaidaConhecimento) -> Resumo:
    return TipoEvento.PASSO, {"trechos": len(saida.trechos)}


def resumo_oferta(saida: SaidaOferta) -> Resumo:
    oferta = saida.oferta
    if oferta is None:
        return TipoEvento.PASSO, {"semOferta": saida.sem_oferta}
    dados = {"percentual": oferta.percentual, "precisaHumano": oferta.precisa_humano}
    return TipoEvento.PASSO, dados


def resumo_redacao(saida: Rascunho) -> Resumo:
    return TipoEvento.PASSO, {"razao": saida.sem_texto}


def resumo_checagem(saida: SaidaChecagem) -> Resumo:
    if not saida.problemas:
        return TipoEvento.PASSO, {"aprovada": saida.aprovada}
    return TipoEvento.CHECAGEM_BARROU, {"problemas": len(saida.problemas)}


def resumo_decisao(saida: Decisao) -> Resumo:
    if saida.acao == "sem_mudanca":
        return TipoEvento.PASSO, {"acao": saida.acao, "motivo": saida.motivo}
    return TipoEvento(saida.acao), {"motivo": saida.motivo}


def criar_fluxo(portas: Portas, execucao: Execucao) -> Workflow:
    e, montar = Etapas(portas), execucao.montar
    guarda = Etapa(Passo.GUARDA, 35, SaidaGuarda, e.guarda, resumo_guarda, lambda s: s.barrada)
    etapas = [
        Etapa(Passo.RISCO, 30, Avaliacao, e.risco, resumo_risco),
        Etapa(Passo.CONHECIMENTO, 10, SaidaConhecimento, e.conhecimento, resumo_conhecimento),
        Etapa(Passo.OFERTA, 5, SaidaOferta, e.oferta, resumo_oferta),
        Etapa(Passo.REDACAO, 114, Rascunho, e.redacao, resumo_redacao),
        Etapa(Passo.CHECAGEM, 5, SaidaChecagem, e.checagem, resumo_checagem),
        Etapa(Passo.DECISAO, 90, Decisao, e.decisao, resumo_decisao),
    ]
    return Workflow(
        id="athena-atendimento",
        name="Atendimento",
        db=None,
        telemetry=False,
        steps=[montar(guarda), e.classificar_e_buscar(execucao), *map(montar, etapas)],
    )


async def atender(portas: Portas, execucao: Execucao, entrada: Entrada) -> Resultado:
    saida, falha = None, None
    try:
        saida = await criar_fluxo(portas, execucao).arun(entrada)
    except FalhaDoPasso as achada:
        falha = achada
    except Exception as outra:
        falha = FalhaDoPasso(Passo.FLUXO, type(outra).__name__)
    if execucao.falha or falha:
        raise execucao.falha or falha
    conteudo = saida.content if saida and saida.status == RunStatus.completed else None
    if isinstance(conteudo, SaidaGuarda) and conteudo.barrada:
        return "devolvida_humano" if conteudo.motivo in DEVOLVIDAS_NA_GUARDA else "barrada"
    if isinstance(conteudo, Decisao):
        return conteudo.acao
    raise FalhaDoPasso(Passo.FLUXO, "SemSaida")
