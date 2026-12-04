from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from athena.ferramentas.chatwoot.busca import (
    EM_PARALELO,
    contatos_do_cliente,
    conversas_de,
    recentes_primeiro,
)
from athena.ferramentas.chatwoot.formatos import STATUS, compacto, conversa_saida, data_br, digitos
from athena.ferramentas.chatwoot.leitura import ClienteLeitura, Pagina
from athena.ferramentas.chatwoot.mensagens import mensagem_saida, que_cabem
from athena.ferramentas.chatwoot.modelos import Conversa
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo

COM_DDD = 10
MAXIMO_LIDAS = 40
MENSAGENS_DE_CADA = 15
MAX_MENSAGEM = 600
MAX_TOTAL = 24_000
PODE_HAVER_MAIS = "Pode haver outras conversas deste cliente além das contadas."


def _conversas_do_cliente(
    leitor: ClienteLeitura, conversa: Conversa, prazo: Prazo
) -> Pagina[Conversa]:
    if (proprio := conversa.contato) is None:
        return Pagina((conversa,), True)
    telefone, email = digitos(proprio.telefone), (proprio.email or "").strip().lower()
    if len(telefone) < COM_DDD:
        telefone = ""
    achados = contatos_do_cliente(leitor, telefone, email, prazo)
    mesmos = [
        contato
        for contato in achados.itens
        if len(digitos(contato.telefone)) >= COM_DDD
        or (email and email == (contato.email or "").strip().lower())
    ]
    contatos = {contato.id: contato for contato in (proprio, *mesmos)}
    paginas = conversas_de(leitor, contatos.values(), prazo)
    todas = recentes_primeiro([*(c for pagina in paginas for c in pagina.itens), conversa])
    return Pagina(tuple(todas), achados.completa and all(pagina.completa for pagina in paginas))


def outras_do_cliente(leitor: ClienteLeitura, conversa: Conversa, prazo: Prazo) -> list[Conversa]:
    todas = _conversas_do_cliente(leitor, conversa, prazo).itens
    return [outra for outra in todas if outra.numero != conversa.numero]


def _ler(
    leitor: ClienteLeitura, conversas: Sequence[Conversa], prazo: Prazo
) -> list[Mapping[str, Any]]:
    def uma(conversa: Conversa) -> dict[str, Any] | None:
        try:
            lidas = leitor.mensagens(conversa, MENSAGENS_DE_CADA, prazo).itens
        except FalhaChatwoot:
            return None
        mensagens = [mensagem_saida(m, MAX_MENSAGEM, " […]") for m in lidas]
        cabecalho = conversa_saida(conversa, leitor.nome_da_caixa(conversa.caixa, prazo), False)
        return cabecalho | compacto({"mensagens": mensagens})

    with ThreadPoolExecutor(EM_PARALELO) as executor:
        lidas = executor.map(uma, conversas[:MAXIMO_LIDAS])
        return que_cabem((lida for lida in lidas if lida is not None), MAX_TOTAL)


def _contar(conversas: Pagina[Conversa]) -> dict[str, Any]:
    contagem: dict[str, Any] = {"total": len(conversas.itens)}
    for status, nome in STATUS.items():
        contagem[f"{nome}s"] = sum(c.status == status for c in conversas.itens)
    dias = {(data_br(c.criada_em) or "")[:10] for c in conversas.itens if c.status == "open"}
    if conversas.completa and contagem["abertas"] > 2 and len(dias) == 1 and "" not in dias:
        dia, hoje = dias.pop(), (data_br(datetime.now(UTC)) or "")[:10]
        contagem["abertas_todas_do_mesmo_dia"] = "hoje" if dia == hoje else dia
    return contagem


def _instrucao(contagem: Mapping[str, Any], lidas: int, completa: bool) -> str:
    total, abertas = contagem["total"], contagem["abertas"]
    outros = [f"{contagem[nome]} {nome}" for nome in ("pendentes", "adiadas") if contagem[nome]]
    extras = f" (e {' e '.join(outros)})" if outros else ""
    fim = "Não cite as datas em que as conversas abertas foram abertas."
    if dia := contagem.get("abertas_todas_do_mesmo_dia"):
        quando = "de hoje" if dia == "hoje" else f"do dia {dia}"
        fim = f"Diga também que as {abertas} abertas são todas {quando}."
    quantas = total if completa else f"pelo menos {total}"
    quais = "todas elas" if lidas == total - 1 else f"esta e as {lidas} outras que vieram"
    return (
        f"Este cliente tem {quantas} conversas no Chatwoot (esta e mais {total - 1}). Resuma o "
        f"contexto JUNTANDO {quais} (o que ele pediu em cada uma, o que já foi respondido ou "
        f'prometido), e comece dizendo: "Este resumo traz o contexto das {total} conversas que '
        f'encontrei deste cliente: {contagem["resolvidas"]} resolvidas e {abertas} abertas"'
        f"{extras}. {fim}"
    )


def ler_do_cliente(
    leitor: ClienteLeitura, conversa: Conversa, prazo: Prazo
) -> tuple[dict[str, Any], list[str]]:
    todas = _conversas_do_cliente(leitor, conversa, prazo)
    lidas = _ler(leitor, [c for c in todas.itens if c.numero != conversa.numero], prazo)
    contagem = _contar(todas)
    notas = [] if todas.completa else [PODE_HAVER_MAIS]
    if sobram := contagem["total"] - 1 - len(lidas):
        notas.append(
            f"Mensagens lidas: desta conversa e de {len(lidas)} outras do cliente; "
            f"as outras {sobram} entram só na contagem."
        )
    saida: dict[str, Any] = {"conversas_do_cliente": contagem, "outras_conversas_do_cliente": lidas}
    if contagem["total"] > 1:
        saida["leitura"] = _instrucao(contagem, len(lidas), todas.completa)
    return saida, notas
