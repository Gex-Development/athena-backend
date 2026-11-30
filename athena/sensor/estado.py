import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

MAX_CARACTERES = 3000

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TELEFONE = re.compile(r"(?<!\w)(?!\d{4}-\d\d-\d\d(?!\d))\+?\d[\d\s().-]{7,}\d(?!\w)")
PEDIDO = re.compile(
    r"(?i:(?<![\w#])(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{8}(?:-[BL]\d{2,3})?(?!\w))"
    r"|#\d{5,}\b|(?i:#(?=[A-Z]*\d)[A-Z0-9]{6,16}\b)|#A[A-Z0-9]{2}Z[A-Z0-9]{4}(?!\w)"
)
LINHA_CITADA = re.compile(r"(?m)^\s*>.*$")
CABECALHO = re.compile(
    r"(?is)\A\s*(?:On|Em)\b[^\n]{0,200}?\b(?:wrote|escreveu):(?=[^\S\n]*(?:\n|\Z))"
    r"|\n\s*(?:On|Em)\b.{0,200}?\b(?:wrote|escreveu):"
)


@dataclass(frozen=True)
class Msg:
    autor: Literal["cliente", "agente"]
    em_utc: str
    texto: str = field(repr=False)


def limpar(texto: str | None) -> str:
    limpo = texto or ""
    if cabecalho := CABECALHO.search(limpo):
        antes, depois = limpo[: cabecalho.start()], limpo[cabecalho.end() :]
        limpo = f"{antes}\n{depois}" if LINHA_CITADA.search(depois) else antes
    return re.sub(r"\n{3,}", "\n\n", LINHA_CITADA.sub("", limpo)).strip()


def mascarar(texto: str) -> str:
    sem_email = EMAIL.sub("[EMAIL]", texto)
    return TELEFONE.sub("[PHONE]", PEDIDO.sub("[ORDER]", sem_email))


def mascarar_tudo(valor: Any) -> Any:
    if isinstance(valor, dict):
        intactas = {chave for chave in valor if mascarar(str(chave)) == chave}
        saida: dict[str, Any] = {}
        for chave, item in valor.items():
            nome = livre = mascarar(str(chave))
            numero = len(saida)
            while chave not in intactas and (livre in saida or livre in intactas):
                numero += 1
                livre = f"{nome} {numero}"
            saida[livre] = mascarar_tudo(item)
        return saida
    if isinstance(valor, list | tuple):
        return [mascarar_tudo(item) for item in valor]
    mascarado = mascarar(str(valor))
    return valor if mascarado == str(valor) else mascarado


def montar(
    mensagens: Sequence[Msg],
    alvo: int | None,
    canal: str,
    produto: str | None = None,
    resumo_pedido: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if alvo is not None and not 0 <= alvo < len(mensagens):
        raise ValueError("a mensagem alvo não está na conversa")
    fim = len(mensagens) if alvo is None else alvo + 1
    conversa = []
    for i, mensagem in enumerate(mensagens[:fim]):
        item: dict[str, Any] = {
            "i": i + 1,
            "from": "customer" if mensagem.autor == "cliente" else "agent",
            "t": mensagem.em_utc,
            "text": mascarar(limpar(mensagem.texto))[:MAX_CARACTERES],
        }
        if i == alvo:
            item["target"] = True
        conversa.append(item)
    estado: dict[str, Any] = {"channel": canal, "conversation": conversa}
    if produto:
        estado["inbox_product"] = mascarar(produto)
    estado["order_summary"] = mascarar_tudo(resumo_pedido or {"identified": False})
    return estado
