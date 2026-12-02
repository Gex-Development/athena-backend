from athena.agentes.modelos import Decisao
from athena.agentes.regras import Caso, motivo_confirmado, oferta_de_uma_pessoa, pedido_incerto
from athena.ferramentas.contratos import Classificacao
from athena.lake.compras import DIAS

COM_TEXTO = {"ok", "sem_confianca", "oferta", "pedido"}
PEDIDO = {
    "encontrado": "encontrado",
    "ambiguo": "mais de um cliente possível",
    "sem_chave": (
        "nenhuma compra achada pelos dados da conversa; a busca cobre as compras da prata"
        f" dos últimos {DIAS} dias, carregadas até o dia anterior"
    ),
    "sem_grupo_na_janela": "nenhuma compra no período do caso",
    "indisponivel": "não consultado, a base de pedidos está fora",
}
RAZAO = {
    "so_humano": "este caso é sempre de uma pessoa",
    "falta_dado": "falta dado para escrever",
    "checagem": "não há texto aprovado na conferência",
    "sem_confianca": "o motivo precisa ser confirmado",
    "oferta": "a oferta precisa de uma pessoa",
    "pedido": "o pedido precisa ser confirmado",
}
CORTADA = "Atenção: a nota completa foi recusada, e parte dela ficou de fora"


def descrever_motivo(lida: Classificacao) -> str:
    nome = lida.motivo or lida.provavel
    if not nome:
        return "não identificado"
    return f"{nome}, {'confirmado' if motivo_confirmado(lida) else 'a confirmar'}"


def detalhes(caso: Caso, decisao: Decisao) -> list[str]:
    rascunho = caso.rascunho
    itens = {"falta_dado": [rascunho.falta or ""], "checagem": caso.checagem.problemas}
    ditos = [" ".join(item.split()) for item in itens.get(decisao.motivo, [])]
    linhas = [f"- {dito}" for dito in ditos if dito]
    if rascunho.texto and caso.checagem.aprovada and decisao.motivo in COM_TEXTO:
        linhas += ["", "Texto sugerido:", rascunho.texto]
    return linhas


def montar_nota(caso: Caso, decisao: Decisao, completa: bool = True) -> str:
    risco, oferta = caso.avaliacao.risco, caso.oferta
    incerto = caso.pedido.pedidos and pedido_incerto(caso.pedido, caso.citados)
    faltas = ", ".join(caso.pedido.nao_consultados)
    duvida = ", a confirmar" if incerto else ""
    duvida += f"; não consultado: {faltas}" if faltas else ""
    sugestao = completa and decisao.motivo == "ok"
    linhas = [
        "Athena: sugestão de resposta" if sugestao else "Athena: caso para revisar",
        f"Motivo: {descrever_motivo(caso.classificacao)}",
        f"Célula: {risco.celula.value}. Prioridade: {risco.prioridade.value}",
        f"Pedido: {PEDIDO[caso.pedido.situacao]}{duvida}",
    ]
    if oferta:
        pessoa = ", precisa de uma pessoa" if incerto or oferta_de_uma_pessoa(oferta) else ""
        linhas.append(f"Oferta: {oferta.percentual:.0%}, US$ {oferta.valor_usd:.2f}{pessoa}")
    if decisao.motivo in RAZAO:
        linhas.append(f"Atenção: {RAZAO[decisao.motivo]}")
    linhas += detalhes(caso, decisao) if completa else [CORTADA]
    return "\n".join(linhas)


def montar_atributos(caso: Caso) -> dict[str, str | int | float | bool | None]:
    lida, risco = caso.classificacao, caso.avaliacao.risco
    return {
        "ia_motivo": lida.motivo,
        "ia_submotivo": lida.submotivo,
        "ia_confianca": lida.confianca.value,
        "ia_versao": lida.versao_catalogo,
        "ia_celula": risco.celula.value,
        "ia_prioridade": risco.prioridade.value,
        "ia_risco": risco.score,
        "ia_irritacao": caso.avaliacao.irritacao,
    }
