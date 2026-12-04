import textwrap
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import cache

from athena.agentes.modelos import Decisao
from athena.agentes.regras import Caso, motivo_confirmado, oferta_de_uma_pessoa, pedido_incerto
from athena.ferramentas.chatwoot import avisos
from athena.ferramentas.chatwoot.avisos import anotar
from athena.ferramentas.chatwoot.travas import TravaChatwoot, conferir_nota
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
DESFECHO = {
    "sem_estorno": "sem estorno",
    "estorno_parcial": "estorno parcial",
    "estorno_com_restocking": "estorno com taxa de devolução",
    "estorno_total": "estorno total",
    "disputa": "em disputa",
}
MAX_PEDIDOS = 6
ANOTADOS = {"ia_motivo": "motivo", "ia_confianca": "confiança"}
PRIORIDADES = ("P3", "P2", "P1", "P0")
PRIORIDADE = {
    "P0": "máxima, exige atenção imediata",
    "P1": "alta, atender antes das demais",
    "P2": "média, atender na ordem da fila",
    "P3": "baixa, sem urgência",
}
SEM_RASTREIO = "Rastreio não encontrado"
RASTREIO_NAO_CONSULTADO = "Rastreio não consultado"
A_CONFIRMAR = "- ⚠️ **Pedido a confirmar**"
LINHA_EM_BRANCO = "\u00a0"
LARGURA_DA_RESPOSTA = 60
BLOCO = "```"
AVISO = "⚠️ **Confira antes de enviar:**"
CONFIRA = f"{AVISO} a conferência automática apontou"
CORTADA = "- a nota completa foi recusada na conferência e parte dela ficou de fora"
PROBLEMAS_NA_NOTA = 3
SEM_TEXTO = {
    "so_humano": "este caso é sempre de uma pessoa",
    "falta_dado": "faltou dado para escrever",
    "checagem": "o texto não passou na conferência",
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
        estado = " (confirmado)" if motivo_confirmado(lida) else duvida
        return f"- **Motivo:** {nome_do_motivo(lida.motivo, lida.submotivo)}{estado}"
    if lida.provavel:
        return f"- **Motivo provável:** {nome_do_motivo(lida.provavel)}{duvida}"
    return "- **Motivo:** o agente não classificou esta conversa"


def no_dia(momento: datetime | None) -> str | None:
    return f"{momento.astimezone(NOVA_YORK):%d/%m/%Y}" if momento else None


def descrever_envio(rastreios: Sequence[Rastreio] | None) -> str:
    if rastreios is None:
        return RASTREIO_NAO_CONSULTADO
    com_codigo = [r for r in rastreios if r.codigo_rastreio]
    if not com_codigo:
        return SEM_RASTREIO
    return f"`{com_codigo[0].codigo_rastreio}`"


def descrever_valor(ficha: FichaPedido) -> str:
    valor = f"US$ {ficha.valor_cobrado_usd:.2f}"
    if ficha.desfecho == "disputa":
        return f"{valor} (em disputa)"
    if ficha.estornado_usd:
        return f"{valor} ({DESFECHO[ficha.desfecho]} de US$ {ficha.estornado_usd:.2f})"
    return valor


def descrever_pedido(
    achado: PedidoEncontrado, ficha: FichaPedido | None, envios: Sequence[Rastreio] | None
) -> list[str]:
    unidades = f" {ficha.unidades} Units" if ficha and ficha.unidades else ""
    produto = f"{achado.produto or 'produto não identificado'}{unidades}"
    linhas = [f"- **Pedido:** {produto}", f"- **Número do pedido:** {achado.codigo}"]
    if ficha:
        linhas.append(f"- **Valor:** {descrever_valor(ficha)}")
    if comprado := no_dia(achado.comprado_em):
        linhas.append(f"- **Data de compra:** {comprado}")
    garantia = ficha.garantia_ate if ficha else None
    vigencia = "vencida em" if achado.fora_da_garantia else "válida até"
    if garantia:
        linhas.append(f"- **Garantia:** {vigencia} {garantia:%d/%m/%Y}")
    elif achado.fora_da_garantia:
        linhas.append("- **Garantia:** vencida")
    return [*linhas, f"- **Rastreio:** {descrever_envio(envios)}"]


def chave_do_pedido(plataforma: str, codigo: str) -> tuple[str, str]:
    return plataforma, normalizar_codigo(codigo)


def envios_do(caso: Caso, achado: PedidoEncontrado) -> list[Rastreio] | None:
    pedido = caso.pedido
    if achado.codigo in pedido.envios:
        return pedido.envios[achado.codigo]
    if len(pedido.pedidos) == 1 and "rastreio" not in pedido.nao_consultados:
        return pedido.rastreios
    return None


def listar_pedidos(caso: Caso, incerto: bool) -> str:
    achados = caso.pedido.pedidos
    if not achados:
        return f"- **Pedido:** {PEDIDO[caso.pedido.situacao]}"
    fichas = [*caso.pedido.fichas, caso.pedido.ficha]
    por_codigo = {chave_do_pedido(f.plataforma, f.codigo): f for f in fichas if f}
    blocos = [
        descrever_pedido(
            achado,
            por_codigo.get(chave_do_pedido(achado.plataforma, achado.codigo)),
            envios_do(caso, achado),
        )
        for achado in achados[:MAX_PEDIDOS]
    ]
    if len(achados) > MAX_PEDIDOS:
        blocos[-1].append(f"- e mais {len(achados) - MAX_PEDIDOS} pedido(s) do mesmo cliente")
    texto = f"\n\n{avisos.PEDIDO}\n".join("\n".join(bloco) for bloco in blocos)
    if not incerto:
        return texto
    faltas = ", ".join(caso.pedido.nao_consultados)
    alerta = A_CONFIRMAR + (f"; não consultado: {faltas}" if faltas else "")
    return f"{alerta}\n{texto}"


def codigos_do_caso(caso: Caso) -> list[str]:
    lidos = [lista for lista in caso.pedido.envios.values() if lista]
    envios = [*caso.pedido.rastreios, *(r for lista in lidos for r in lista)]
    rastreios = [r.codigo_rastreio for r in envios if r.codigo_rastreio]
    return [*rastreios, *(achado.codigo for achado in caso.pedido.pedidos)]


def descrever_prioridade(risco: Risco) -> str:
    faltam = ", ".join(FATOR.get(nome, nome) for nome in risco.sem_leitura)
    nivel = risco.prioridade.value
    texto = f"{nivel.removeprefix('P')} — {PRIORIDADE[nivel]}"
    return texto + (f" (sem ler: {faltam})" if faltam else "")


def linha_em_destaque(linha: str) -> list[str]:
    limpa = " ".join(linha.replace("**", "").replace("`", "'").split())
    if limpa.startswith(("* ", "- ")):
        limpa = "• " + limpa[2:]
    recuo = "  " if limpa.startswith("• ") else ""
    quebradas = textwrap.wrap(
        limpa,
        LARGURA_DA_RESPOSTA,
        subsequent_indent=recuo,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return quebradas or [LINHA_EM_BRANCO]


def conferir_antes(problemas: Sequence[str]) -> str:
    vistos = [" ".join(p.split()) for p in problemas[:PROBLEMAS_NA_NOTA] if p.strip()]
    return f"{CONFIRA} {'; '.join(vistos)}." if vistos else f"{CONFIRA} um problema."


def em_destaque(texto: str) -> list[str]:
    if not texto.strip():
        return []
    linhas = [parte for linha in texto.strip().splitlines() for parte in linha_em_destaque(linha)]
    return [BLOCO, *linhas, BLOCO]


def sem_dado_pessoal(texto: str) -> str:
    try:
        conferir_nota(texto)
    except TravaChatwoot:
        return ""
    return texto


def montar_nota(
    caso: Caso,
    decisao: Decisao,
    completa: bool = True,
    resumo: str | None = None,
    titulo: str = avisos.TITULO,
    outras: Sequence[str] = (),
) -> str:
    risco, oferta, rascunho = caso.avaliacao.risco, caso.oferta, caso.rascunho
    incerto = bool(caso.pedido.pedidos) and pedido_incerto(caso.pedido, caso.citados)
    razao = decisao.motivo
    classificacao = [
        descrever_motivo(caso.classificacao, razao),
        f"- **Prioridade:** {descrever_prioridade(risco)}",
    ]
    if oferta:
        humana = incerto or oferta_de_uma_pessoa(oferta)
        pessoa = ", precisa de uma pessoa" if humana else ""
        valor = f"{oferta.percentual:.0%}, US$ {oferta.valor_usd:.2f}{pessoa}"
        classificacao.append(f"- **Oferta:** {valor}")
    texto = rascunho.texto if completa else None
    aviso = sem_dado_pessoal(" ".join((rascunho.falta or "").split())) if completa else ""
    citado = em_destaque(texto or "")
    if citado and not caso.checagem.aprovada:
        citado = [conferir_antes(caso.checagem.problemas), *citado]
    if citado and aviso:
        citado = [f"{AVISO} {aviso}", *citado]
    if not completa and rascunho.texto:
        citado = [CORTADA]
    elif not citado:
        porque = ": ".join(filter(None, (SEM_TEXTO.get(razao), aviso)))
        citado = ["- a Athena não sugeriu resposta desta vez" + (f" ({porque})" if porque else "")]
    pedidos = listar_pedidos(caso, incerto)
    nota = anotar(anotar(titulo, *classificacao), pedidos, secao=avisos.PEDIDO)
    if resumo and completa:
        nota = anotar(nota, resumo, secao=avisos.RESUMO)
    nota = anotar(nota, *citado, secao=avisos.RESPOSTA)
    return anotar(nota, *outras, secao=avisos.OUTRAS)


def montar_atributos(caso: Caso) -> dict[str, str | int | float | bool | None]:
    lida, risco = caso.classificacao, caso.avaliacao.risco
    pedidos = ", ".join(dict.fromkeys(achado.codigo for achado in caso.pedido.pedidos))
    return {
        "ia_motivo": lida.motivo,
        "ia_submotivo": lida.submotivo,
        "ia_confianca": lida.confianca.value,
        "ia_celula": risco.celula.value,
        "ia_prioridade": risco.prioridade.value,
        "ia_risco": risco.score,
        "ia_irritacao": caso.avaliacao.irritacao,
        "ia_pedidos": pedidos or None,
    }


def montar_leitura(caso: Caso) -> dict[str, str | int | float | bool | None]:
    lida = caso.classificacao
    return montar_atributos(caso) | {"ia_motivo": lida.motivo or lida.provavel}


def prioridade_subiu(antes: str, agora: str) -> bool:
    nivel = {valor: n for n, valor in enumerate(PRIORIDADES)}
    return nivel.get(agora, -1) > nivel.get(antes, -1)


def dito(chave: str, valor: str) -> str:
    if chave == "ia_prioridade":
        return PRIORIDADE.get(valor, valor).split(",")[0]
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
