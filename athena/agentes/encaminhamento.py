from athena.agentes.modelos import Entrada
from athena.agentes.regras import Caso
from athena.ferramentas.chatwoot.avisos import Desfecho, anotar, linha_do_time
from athena.ferramentas.contratos import Canal, Celula, EntradaGravacao

ETIQUETA_PRINCIPAL = "athena-ai"
ETIQUETAS_DO_CANAL = {Canal.SMS: ["sms"], Canal.EMAIL: ["email"]}


def fila_do_sms(entrada: Entrada, caso: Caso) -> bool:
    return entrada.canal == Canal.SMS and caso.avaliacao.risco.celula != Celula.RETENCAO


def razao_sem_time(entrada: Entrada, caso: Caso) -> Desfecho | None:
    if entrada.time_do_analista:
        return "do_analista"
    if entrada.tem_time:
        return "ja_tem"
    if entrada.tem_agente:
        return "com_agente"
    if fila_do_sms(entrada, caso):
        return "sms"
    return None if caso.avaliacao.celula_lida else "duvida"


def encaminhar(gravacao: EntradaGravacao, entrada: Entrada, caso: Caso) -> EntradaGravacao:
    do_canal = ETIQUETAS_DO_CANAL.get(entrada.canal, [])
    etiquetas = [ETIQUETA_PRINCIPAL, *gravacao.etiquetas, *do_canal]
    nota, razao = gravacao.nota_privada, razao_sem_time(entrada, caso)
    if nota and razao:
        nota = anotar(nota, linha_do_time(razao))
    celula = None if razao else caso.avaliacao.risco.celula
    lida = caso.avaliacao.risco.celula if caso.avaliacao.celula_lida else None
    pede = razao in ("ja_tem", "com_agente") and not fila_do_sms(entrada, caso)
    repasse = lida if pede else None
    mudancas = {"etiquetas": etiquetas, "nota_privada": nota, "celula": celula, "repasse": repasse}
    return gravacao.model_copy(update=mudancas)
