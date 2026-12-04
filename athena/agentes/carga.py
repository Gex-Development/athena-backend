from collections.abc import Callable, Mapping, Sequence, Set

from athena.agentes.duplicado import conversa_original
from athena.agentes.modelos import Entrada, EntradaRecusada
from athena.agentes.resumo import roteiro_de
from athena.ferramentas.celula import reconhecer_48h
from athena.ferramentas.chatwoot.avisos import TITULOS
from athena.ferramentas.chatwoot.formatos import STATUS
from athena.ferramentas.chatwoot.leitura import ClienteLeitura, Pagina
from athena.ferramentas.chatwoot.modelos import Conversa
from athena.ferramentas.chatwoot.modelos import Mensagem as DoChatwoot
from athena.ferramentas.chatwoot.relacionadas import outras_do_cliente
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.contratos import Canal, Celula, Fala, Mensagem
from athena.ferramentas.mascara import mascarar
from athena.fila import Item
from athena.identificacao.janela import NOVA_YORK

MAX_MENSAGENS = 100
MAX_OUTRAS = 5
PRAZO = 18.0
DO_CLIENTE = 0
AUTORES = {DO_CLIENTE: "cliente", 1: "agente"}
CANAIS = {
    "Channel::Email": Canal.EMAIL,
    "Channel::Sms": Canal.SMS,
    "Channel::TwilioSms": Canal.SMS,
    "Channel::Whatsapp": Canal.WHATSAPP,
}


class MensagemNaoAchada(Exception):
    pass


def canal_da(conversa: Conversa, caixas_sms: Set[int] = frozenset()) -> Canal:
    contato = conversa.contato
    so_telefone = contato is not None and bool(contato.telefone) and not contato.email
    if conversa.caixa in caixas_sms or (conversa.canal == "Channel::Api" and so_telefone):
        return Canal.SMS
    return CANAIS.get(conversa.canal or "", Canal.EMAIL)


def texto_da(mensagem: DoChatwoot) -> str:
    return mascarar(mensagem.texto or "").strip()


def publicas(mensagens: Sequence[DoChatwoot]) -> list[DoChatwoot]:
    return [m for m in mensagens if m.tipo in AUTORES and not m.privada]


def falas_de(mensagens: Sequence[DoChatwoot]) -> list[Fala]:
    return [
        Fala(autor=AUTORES[m.tipo], em_utc=m.criada_em, texto=texto_da(m))
        for m in publicas(mensagens)
    ]


def ate_a_mensagem(mensagens: Sequence[DoChatwoot], mensagem_id: int) -> list[DoChatwoot]:
    posicao = next((i for i, m in enumerate(mensagens) if m.id == mensagem_id), None)
    if posicao is None:
        raise MensagemNaoAchada
    congeladas = list(mensagens[: posicao + 1])
    atendida = congeladas[-1]
    if atendida.tipo != DO_CLIENTE or atendida.privada:
        raise EntradaRecusada
    return publicas(congeladas)


def novas_de(mensagens: Sequence[DoChatwoot], mensagem_id: int) -> list[DoChatwoot]:
    ate = list(mensagens[: [m.id for m in mensagens].index(mensagem_id) + 1])
    notas = [n for n, m in enumerate(ate) if m.privada and (m.texto or "").startswith(TITULOS)]
    novas = [m for m in publicas(ate[notas[-1] + 1 :]) if texto_da(m)] if notas else []
    return novas if any(m.tipo == DO_CLIENTE for m in novas) else []


def linhas_das_outras(outras: Sequence[Conversa], link: Callable[[int], str]) -> list[str]:
    linhas = []
    for outra in outras[:MAX_OUTRAS]:
        status = STATUS.get(outra.status or "", outra.status)
        criada = outra.criada_em
        dia = f"criada em {criada.astimezone(NOVA_YORK):%d/%m/%Y}" if criada else None
        detalhes = ", ".join(filter(None, (status, dia)))
        linhas.append(f"- [#{outra.numero}]({link(outra.numero)}) — {detalhes}".rstrip(" —"))
    if len(outras) > MAX_OUTRAS:
        linhas.append(f"- e mais {len(outras) - MAX_OUTRAS} conversa(s) do mesmo cliente")
    return linhas


def celula_gravada(conversa: Conversa) -> Celula | None:
    gravada = conversa.celula_gravada
    return Celula(gravada) if isinstance(gravada, str) and gravada in set(Celula) else None


def da_48h(conversa: Conversa, mensagens: Sequence[DoChatwoot], etiquetas: Set[str]) -> bool:
    textos = (str(conversa.assunto or ""), *(m.texto or "" for m in mensagens))
    return reconhecer_48h(textos, conversa.etiquetas or (), conversa.codigo_48h, etiquetas)


def montar_entrada(
    item: Item,
    conversa: Conversa,
    lidas: Pagina[DoChatwoot],
    etiquetas_48h: Set[str] = frozenset(),
    caixas_sms: Set[int] = frozenset(),
    times: Mapping[int, Celula] | None = None,
    outras: Sequence[str] = (),
    original: int | None = None,
) -> Entrada:
    contato = conversa.contato
    if contato is None:
        raise EntradaRecusada
    todas = ate_a_mensagem(lidas.itens, item.mensagem_id)
    ate_aqui = [m for m in todas if m is todas[-1] or texto_da(m)]
    do_cliente = {
        m.id: Mensagem(
            conversa_id=conversa.numero,
            contato_id=contato.id,
            texto=texto_da(m),
            recebida_em=m.criada_em,
        )
        for m in ate_aqui
        if m.tipo == DO_CLIENTE
    }
    do_grupo = {item.mensagem_id, *item.mensagens_agrupadas}
    sem_resposta = lidas.completa and all(m.tipo == DO_CLIENTE for m in todas)
    trocada = item.time_pedido is not None
    return Entrada(
        fila_id=item.id,
        tentativa=item.tentativas,
        caixa_id=conversa.caixa,
        mensagem_id=item.mensagem_id,
        mensagem=do_cliente[item.mensagem_id],
        canal=canal_da(conversa, caixas_sms),
        falas=falas_de(ate_aqui),
        recentes=[m for numero, m in do_cliente.items() if numero not in do_grupo],
        nome=contato.nome,
        email=contato.email,
        telefone=contato.telefone,
        recusas_anteriores=0 if sem_resposta else None,
        leitura_completa=lidas.completa,
        celula_48h=da_48h(conversa, ate_aqui, etiquetas_48h),
        tem_time=conversa.time is not None,
        tem_agente=conversa.responsavel is not None,
        celula_gravada=celula_gravada(conversa),
        original=original,
        reclassificada=trocada,
        time_do_analista=(times or {}).get(conversa.time or 0) if trocada else None,
        novas=falas_de(novas_de(lidas.itens, item.mensagem_id)) if trocada else [],
        roteiro=roteiro_de(publicas(lidas.itens), contato.nome),
        outras=list(outras),
    )


def original_do_contato(leitor: ClienteLeitura, conversa: Conversa, prazo: Prazo) -> int | None:
    if conversa.contato is None:
        return None
    try:
        do_contato = leitor.conversas_do_contato(conversa.contato.id, prazo).itens
    except FalhaChatwoot:
        return None
    return conversa_original(conversa, do_contato)


def carregar_do_chatwoot(
    leitor: ClienteLeitura,
    item: Item,
    etiquetas_48h: Set[str] = frozenset(),
    caixas_sms: Set[int] = frozenset(),
    times: Mapping[int, Celula] | None = None,
    link: Callable[[int], str] | None = None,
) -> Entrada:
    prazo = Prazo(PRAZO)
    conversa = leitor.conversa(item.conversa_id, prazo)
    if conversa is None:
        raise EntradaRecusada
    lidas = leitor.mensagens(conversa, MAX_MENSAGENS, prazo)
    outras: list[str] = []
    original = None
    if link:
        if item.time_pedido is None:
            original = original_do_contato(leitor, conversa, prazo)
        try:
            outras = linhas_das_outras(outras_do_cliente(leitor, conversa, prazo), link)
        except FalhaChatwoot:
            outras = []
    marcas = etiquetas_48h, caixas_sms, times, outras, original
    return montar_entrada(item, conversa, lidas, *marcas)
