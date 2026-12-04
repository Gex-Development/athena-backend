from athena.agentes.modelos import Entrada
from athena.agentes.regras import Caso, motivo_confirmado
from athena.ferramentas.chatwoot.avisos import Desfecho, anotar, linha_do_time
from athena.ferramentas.contratos import Canal, Celula, EntradaGravacao

ETIQUETAS_DO_CANAL = {Canal.SMS: ["sms"], Canal.EMAIL: ["email"]}


def razao_sem_time(entrada: Entrada, caso: Caso) -> Desfecho | None:
    if entrada.tem_time:
        return "ja_tem"
    if entrada.canal == Canal.SMS and caso.avaliacao.risco.celula != Celula.RETENCAO:
        return "sms"
    return None if motivo_confirmado(caso.classificacao) else "duvida"


def encaminhar(gravacao: EntradaGravacao, entrada: Entrada, caso: Caso) -> EntradaGravacao:
    etiquetas = [*gravacao.etiquetas, *ETIQUETAS_DO_CANAL.get(entrada.canal, [])]
    nota, razao = gravacao.nota_privada, razao_sem_time(entrada, caso)
    if nota and razao:
        nota = anotar(nota, linha_do_time(razao))
    celula = caso.avaliacao.risco.celula if nota and not razao else None
    mudancas = {"etiquetas": etiquetas, "nota_privada": nota, "celula": celula}
    return gravacao.model_copy(update=mudancas)
