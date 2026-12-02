from collections.abc import Mapping
from typing import Any

from athena.ferramentas.chatwoot.entrada import limite, numero_da_conversa
from athena.ferramentas.chatwoot.formatos import HORARIOS, compacto, conversa_saida
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.mensagens import anexo_saida, mensagem_saida, que_cabem
from athena.ferramentas.chatwoot.modelos import Mensagem
from athena.ferramentas.chatwoot.relacionadas import ler_do_cliente
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo

MAX_MENSAGEM = 2_000
MAX_TRANSCRICAO = 30_000
SEM_OUTRAS = "Não consegui verificar agora as outras conversas deste cliente."


def _com_anexos(mensagem: Mensagem) -> dict[str, Any]:
    anexos = [anexo_saida(anexo) for anexo in mensagem.anexos]
    saida = mensagem_saida(mensagem, MAX_MENSAGEM, " […mensagem cortada]")
    return saida | compacto({"anexos": anexos})


def ler_conversa(
    leitor: ClienteLeitura, argumentos: Mapping[str, Any], prazo: Prazo
) -> dict[str, Any]:
    numero = numero_da_conversa(argumentos.get("conversa"))
    conversa = leitor.conversa(numero, prazo)
    if conversa is None:
        nota = f"Conversa #{numero} não encontrada nas caixas liberadas do Chatwoot."
        return {"conversa": None, "nota": nota}
    pagina = leitor.mensagens(conversa, limite(argumentos.get("limite"), 80, 200), prazo)
    itens = [_com_anexos(mensagem) for mensagem in pagina.itens]
    mostradas = que_cabem(reversed(itens), MAX_TRANSCRICAO)[::-1]
    notas = []
    if not pagina.completa:
        notas.append(f"Mostrando as {len(mostradas)} mensagens mais recentes; pode haver outras.")
    if fora := len(itens) - len(mostradas):
        notas.append(f"As {fora} mensagens mais antigas deste trecho ficaram de fora por tamanho.")
    caixa = leitor.nome_da_caixa(conversa.caixa, prazo)
    try:
        do_cliente, avisos = ler_do_cliente(leitor, conversa, prazo)
    except FalhaChatwoot:
        do_cliente, avisos = {}, [SEM_OUTRAS]
    return compacto(
        {
            "conversa": conversa_saida(conversa, caixa, True),
            "total_mensagens": len(itens) if pagina.completa else None,
            "mostrando": len(mostradas),
            "notas": notas + avisos,
            "mensagens": mostradas,
            **do_cliente,
            "horarios": HORARIOS,
        }
    )
