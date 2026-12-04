from typing import Literal

type Desfecho = Literal[
    "atribuido", "mantido", "sem_time", "recusado", "ja_tem", "com_agente", "duvida", "sms"
]

LINHA_DA_CELULA = "Célula:"
LINHA_DO_TIME: dict[Desfecho, str] = {
    "atribuido": "Time: {celula}, atribuído pela Athena",
    "mantido": "Time: mantido; outra pessoa ou automação mexeu no time da conversa",
    "sem_time": "Time: não atribuído; falta um time válido para a célula {celula} na configuração",
    "recusado": "Time: não atribuído; o Chatwoot não confirmou o time da célula {celula}",
    "ja_tem": "Time: mantido; a conversa já tinha time quando foi lida",
    "com_agente": "Time: não atribuído pela Athena; a conversa já tem um agente responsável",
    "duvida": "Time: não atribuído pela Athena; a célula precisa ser confirmada",
    "sms": "Time: não atribuído pela Athena; conversa de SMS fora da Retenção segue na fila do SMS",
}
LINHA_DE_TIME = "Time:"
REPASSE = "Orientação: repassar a conversa para o time {celula}"
ETIQUETAS_RECUSADAS = "Etiquetas não confirmadas pelo Chatwoot: {etiquetas}"


def linha_do_time(desfecho: Desfecho, celula: str = "") -> str:
    return LINHA_DO_TIME[desfecho].format(celula=celula)


def anotar(nota: str, *avisos: str, depois: str = LINHA_DA_CELULA) -> str:
    linhas = nota.split("\n")
    marcadas = (n for n, linha in enumerate(linhas, 1) if linha.startswith(depois))
    posicao = next(marcadas, len(linhas))
    return "\n".join([*linhas[:posicao], *avisos, *linhas[posicao:]])
