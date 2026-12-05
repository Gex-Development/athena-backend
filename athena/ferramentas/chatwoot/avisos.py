from typing import Literal

type Desfecho = Literal[
    "atribuido",
    "mantido",
    "sem_time",
    "recusado",
    "ja_tem",
    "com_agente",
    "duvida",
    "sms",
    "do_analista",
]

TITULO = "🧠 **Classificação inicial · Athena**"
RECLASSIFICACAO = "🧠 **Reclassificação por troca de time · Athena**"
TITULO_DA_BARRADA = "🧠 **Conversa barrada · Athena**"
TITULOS = (TITULO, RECLASSIFICACAO, TITULO_DA_BARRADA)
RESUMO = "**📝 Resumo do caso**"
CLASSIFICACAO = "**📋 Classificação**"
PEDIDO = "**📦 Pedido**"
MUDANCAS = "**🔄 O que mudou**"
ATENCAO = "**📌 Pendências**"
RESPOSTA = "**💬 Resposta sugerida**"
OUTRAS = "**🔗 Outras conversas do cliente**"
ORDEM = (RESUMO, PEDIDO, CLASSIFICACAO, MUDANCAS, ATENCAO, RESPOSTA, OUTRAS)
CELULAS = {"sac": "SAC", "retencao": "Retenção", "bko": "BKO"}
LINHA_DO_TIME: dict[Desfecho, str] = {
    "atribuido": "atribuído pela Athena",
    "mantido": "mantido; outra pessoa ou automação mexeu no time da conversa",
    "sem_time": "não atribuído; falta um time válido para esta célula na configuração",
    "recusado": "não atribuído; o Chatwoot não confirmou o time desta célula",
    "ja_tem": "mantido; a conversa já tinha time quando foi lida",
    "com_agente": "não atribuído pela Athena; a conversa já tem um agente responsável",
    "duvida": "não atribuído pela Athena; a célula precisa ser confirmada",
    "sms": "não atribuído pela Athena; conversa de SMS fora da Retenção segue na fila do SMS",
    "do_analista": "definido pelo analista",
}
REPASSE = "- **Orientação:** repassar a conversa para o time {celula}"
ETIQUETAS_RECUSADAS = "- etiquetas não confirmadas pelo Chatwoot: {etiquetas}"


def nome_da_celula(celula: str) -> str:
    return CELULAS.get(celula, celula)


def repasse_para(celula: str) -> str:
    return REPASSE.format(celula=nome_da_celula(celula))


def linha_do_time(desfecho: Desfecho) -> str:
    return f"- **Time:** {LINHA_DO_TIME[desfecho]}"


def anotar(nota: str, *itens: str, secao: str = CLASSIFICACAO) -> str:
    if not itens:
        return nota
    blocos = nota.split("\n\n")
    titulos = [bloco.partition("\n")[0] for bloco in blocos]
    if secao not in titulos:
        seguintes = ORDEM[ORDEM.index(secao) + 1 :]
        posicao = next((n for n, t in enumerate(titulos) if t in seguintes), len(blocos))
        blocos.insert(posicao, secao)
        titulos.insert(posicao, secao)
    posicao = titulos.index(secao)
    blocos[posicao] = "\n".join([blocos[posicao], *itens])
    return "\n\n".join(blocos)
