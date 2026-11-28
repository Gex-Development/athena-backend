import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

MAX_CARACTERES = 3000

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TELEFONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)")
PEDIDO = re.compile(
    r"(?<![\w#])(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*\d)[A-Z0-9]{8}(?:-[BL]\d{2,3})?(?!\w)|#\d{5,7}\b"
)
LINHA_CITADA = re.compile(r"(?m)^\s*>.*$")
HISTORICO_CITADO = re.compile(r"(?is)\n\s*On .{0,200}?wrote:.*$")


@dataclass(frozen=True)
class Msg:
    autor: Literal["cliente", "agente"]
    em_utc: str
    texto: str = field(repr=False)


def limpar(texto: str | None) -> str:
    sem_citacao = LINHA_CITADA.sub("", HISTORICO_CITADO.sub("", texto or ""))
    return re.sub(r"\n{3,}", "\n\n", sem_citacao).strip()


def mascarar(texto: str) -> str:
    sem_email = EMAIL.sub("[EMAIL]", texto)
    return TELEFONE.sub("[PHONE]", PEDIDO.sub("[ORDER]", sem_email))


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
        estado["inbox_product"] = produto
    estado["order_summary"] = resumo_pedido or {"identified": False}
    return estado
