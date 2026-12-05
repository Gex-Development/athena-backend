from collections.abc import Mapping, Sequence
from functools import cache

from athena.agentes.modelos import Decisao
from athena.agentes.regras import Caso, motivo_confirmado, oferta_de_uma_pessoa, pedido_incerto
from athena.ferramentas.chatwoot import avisos
from athena.ferramentas.chatwoot.avisos import anotar
from athena.ferramentas.contratos import (
    Classificacao,
    FichaPedido,
    PedidoEncontrado,
    Rastreio,
    Risco,
)
from athena.identificacao.janela import NOVA_YORK, normalizar_codigo
from athena.sensor import catalogo

PEDIDO = {
    "encontrado": "encontrado",
    "ambiguo": "mais de um cliente possível",
    "sem_chave": "não encontrado",
    "sem_grupo_na_janela": "nenhuma compra no período do caso",
    "indisponivel": "não consultado, a base de pedidos está fora",
}
RAZAO = {
    "so_humano": "este caso é sempre de uma pessoa",
    "falta_dado": "falta dado para escrever",
    "checagem": "não aprovado na conferência",
    "sem_confianca": "o motivo precisa ser confirmado",
    "oferta": "a oferta precisa de uma pessoa",
    "pedido": "o pedido precisa ser confirmado",
    "aviso": "revise o aviso antes de enviar",
}
DESFECHO = {
    "sem_estorno": "sem estorno",
    "estorno_parcial": "estorno parcial",
    "estorno_com_restocking": "estorno com taxa de devolução",
    "estorno_total": "estorno total",
    "disputa": "em disputa",
}
MAX_PEDIDOS = 6
PLATAFORMAS = {
    "buygoods": "BuyGoods",
    "clickbank": "ClickBank",
    "cartpanda": "Cartpanda",
    "digistore": "Digistore24",
    "digistore24": "Digistore24",
    "perfectpay": "PerfectPay",
    "pagamerican": "PagAmerican",
}
CORTADA = "a nota completa foi recusada, e parte dela ficou de fora"
ANOTADOS = {"ia_motivo": "motivo", "ia_confianca": "confiança"}
PRIORIDADES = ("P3", "P2", "P1", "P0")
PRIORIDADE = {
    "P0": "prioridade máxima, exige atenção imediata",
    "P1": "prioridade alta, atender antes das demais",
    "P2": "prioridade média, atender na ordem da fila",
    "P3": "prioridade baixa, sem urgência",
}
FATOR = {
    "valor": "valor do pedido",
    "ameaca_disputa": "ameaça de disputa",
    "exposicao_reembolso": "exposição a reembolso",
    "irritacao": "irritação",
    "irritacao_subindo": "irritação subindo",
}


@cache
def nomes_do_catalogo() -> dict[str, tuple[str, dict[str, str]]]:
    motivos = catalogo.carregar().motivos
    return {m.codigo: (m.nome, {s.codigo: s.nome for s in m.submotivos}) for m in motivos}


def nome_do_motivo(codigo: str, submotivo: str | None = None) -> str:
    nome, submotivos = nomes_do_catalogo().get(codigo, (codigo, {}))
    do_submotivo = submotivos.get(submotivo or "")
    return f"{nome} › {do_submotivo}" if do_submotivo else nome


def descrever_motivo(lida: Classificacao, razao: str) -> str:
    duvida = "" if razao == "sem_confianca" else " (a confirmar)"
    if lida.motivo:
        confirmado = motivo_confirmado(lida) and razao != "sem_confianca"
        estado = " (confirmado)" if confirmado else duvida
        return f"- **Motivo:** {nome_do_motivo(lida.motivo, lida.submotivo)}{estado}"
    if lida.provavel:
        return f"- **Motivo provável:** {nome_do_motivo(lida.provavel)}{duvida}"
    return "- **Motivo:** o agente não classificou esta conversa"


def descrever_pedido(achado: PedidoEncontrado, ficha: FichaPedido | None) -> str:
    comprado = achado.comprado_em
    dia = f"{comprado.astimezone(NOVA_YORK):%d/%m/%Y}" if comprado else None
    plataforma = PLATAFORMAS.get(achado.plataforma.lower(), achado.plataforma)
    partes = [achado.produto, plataforma, dia]
    if ficha:
        estornado = ficha.estornado_usd if ficha.desfecho != "disputa" else None
        estorno = f" de US$ {estornado:.2f}" if estornado else ""
        garantia = f"garantia até {ficha.garantia_ate:%d/%m/%Y}" if ficha.garantia_ate else None
        cobrado = f"cobrado US$ {ficha.valor_cobrado_usd:.2f}"
        partes += [cobrado, DESFECHO[ficha.desfecho] + estorno, garantia]
    partes.append("fora da garantia" if achado.fora_da_garantia else None)
    return f"- `{achado.codigo}` — " + ", ".join(filter(None, partes))


def descrever_rastreio(rastreio: Rastreio) -> str:
    enviado, entregue = rastreio.enviado_em, rastreio.entregue_em
    partes = [
        rastreio.transportadora,
        rastreio.status,
        f"enviado em {enviado.astimezone(NOVA_YORK):%d/%m/%Y}" if enviado else None,
        f"entregue em {entregue.astimezone(NOVA_YORK):%d/%m/%Y}" if entregue else None,
    ]
    return f"- **Rastreio:** `{rastreio.codigo_rastreio}` — " + ", ".join(filter(None, partes))


def chave_do_pedido(plataforma: str, codigo: str) -> tuple[str, str]:
    return plataforma, normalizar_codigo(codigo)


def listar_pedidos(caso: Caso) -> list[str]:
    achados = caso.pedido.pedidos
    fichas = [*caso.pedido.fichas, caso.pedido.ficha]
    por_codigo = {chave_do_pedido(f.plataforma, f.codigo): f for f in fichas if f}
    linhas = [
        descrever_pedido(achado, por_codigo.get(chave_do_pedido(achado.plataforma, achado.codigo)))
        for achado in achados[:MAX_PEDIDOS]
    ]
    if len(achados) > MAX_PEDIDOS:
        linhas.append(f"- e mais {len(achados) - MAX_PEDIDOS} pedido(s) do mesmo cliente")
    return linhas + [descrever_rastreio(r) for r in caso.pedido.rastreios if r.codigo_rastreio]


def codigos_do_caso(caso: Caso) -> list[str]:
    rastreios = [r.codigo_rastreio for r in caso.pedido.rastreios if r.codigo_rastreio]
    return [*rastreios, *(achado.codigo for achado in caso.pedido.pedidos)]


def descrever_prioridade(risco: Risco) -> str:
    faltam = ", ".join(FATOR.get(nome, nome) for nome in risco.sem_leitura)
    nivel = risco.prioridade.value
    return f"{nivel} — {PRIORIDADE[nivel]}" + (f" (sem ler: {faltam})" if faltam else "")


def montar_nota(
    caso: Caso,
    decisao: Decisao,
    completa: bool = True,
    resumo: str | None = None,
    titulo: str = avisos.TITULO,
    outras: Sequence[str] = (),
) -> str:
    risco, oferta, rascunho = caso.avaliacao.risco, caso.oferta, caso.rascunho
    incerto = caso.pedido.pedidos and pedido_incerto(caso.pedido, caso.citados)
    faltas = ", ".join(caso.pedido.nao_consultados)
    razao = decisao.motivo
    duvida = ", a confirmar" if incerto and razao != "pedido" else ""
    duvida += f"; não consultado: {faltas}" if faltas else ""
    classificacao = [
        descrever_motivo(caso.classificacao, razao),
        f"- **Prioridade:** {descrever_prioridade(risco)}",
    ]
    pedido = [f"- **Situação:** {PEDIDO[caso.pedido.situacao]}{duvida}", *listar_pedidos(caso)]
    if oferta:
        humana = razao != "oferta" and (incerto or oferta_de_uma_pessoa(oferta))
        pessoa = ", precisa de uma pessoa" if humana else ""
        pedido.append(f"- **Oferta:** {oferta.percentual:.0%}, US$ {oferta.valor_usd:.2f}{pessoa}")
    dito = " ".join((rascunho.falta or "").split()) if completa else CORTADA
    atencao = [f"- {item}" for item in (RAZAO.get(razao), dito) if item]
    texto = rascunho.texto if completa and caso.checagem.aprovada else None
    citado = [f"> {linha}".rstrip() for linha in (texto or "").strip().splitlines()]
    nota = anotar(anotar(titulo, *classificacao), *pedido, secao=avisos.PEDIDO)
    if resumo and completa:
        nota = anotar(nota, resumo, secao=avisos.RESUMO)
    nota = anotar(nota, *atencao, secao=avisos.ATENCAO)
    nota = anotar(nota, *citado, secao=avisos.RESPOSTA)
    return anotar(nota, *outras, secao=avisos.OUTRAS)


def montar_atributos(caso: Caso) -> dict[str, str | int | float | bool | None]:
    lida, risco = caso.classificacao, caso.avaliacao.risco
    return {
        "ia_motivo": lida.motivo,
        "ia_submotivo": lida.submotivo,
        "ia_confianca": lida.confianca.value,
        "ia_celula": risco.celula.value,
        "ia_prioridade": risco.prioridade.value,
        "ia_risco": risco.score,
        "ia_irritacao": caso.avaliacao.irritacao,
    }


def montar_leitura(caso: Caso) -> dict[str, str | int | float | bool | None]:
    lida = caso.classificacao
    return montar_atributos(caso) | {"ia_motivo": lida.motivo or lida.provavel}


def prioridade_subiu(antes: str, agora: str) -> bool:
    nivel = {valor: n for n, valor in enumerate(PRIORIDADES)}
    return nivel.get(agora, -1) > nivel.get(antes, -1)


def dito(chave: str, valor: str) -> str:
    return nome_do_motivo(valor) if chave == "ia_motivo" else valor.replace("_", " ")


def listar_mudancas(
    lidos: Mapping[str, str], novos: Mapping[str, object], toda_prioridade: bool = False
) -> list[str] | None:
    nomes = ANOTADOS | {"ia_prioridade": "prioridade"}
    vistos = [chave for chave in nomes if chave in lidos]
    if not vistos:
        return None
    mudou = []
    for chave in vistos:
        antes, agora = lidos[chave], str(novos.get(chave) or "").strip()
        vale = chave in ANOTADOS or toda_prioridade or prioridade_subiu(antes, agora)
        if antes != agora and vale:
            era, ficou = (dito(chave, valor) or "vazio" for valor in (antes, agora))
            mudou.append(f"{nomes[chave]} de {era} para {ficou}")
    return mudou


def anotar_mudancas(nota: str, mudou: list[str] | None) -> str:
    return anotar(nota, *(f"- {item}" for item in mudou or ()), secao=avisos.MUDANCAS)
