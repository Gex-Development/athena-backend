from collections.abc import Iterator
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any

from athena.ferramentas.mascara import NOME_DO_CLIENTE, sem_contato
from athena.redator.briefing import Briefing, PedidoDoBriefing
from athena.redator.pedidos import pedido_da_oferta, pedido_indicado

MAX_FICHA = 14_000
DO_CLIENTE = frozenset(
    {"cliente", "pedido_a_cancelar", "mensagens_do_cliente", "respostas_da_equipe"}
)
SEM_FICHA = (
    "Este produto não tem ficha oficial disponível: não descreva o que o produto é, faz, "
    "contém ou para que serve."
)


def em_dolar(valor: Decimal) -> str:
    with localcontext(rounding=ROUND_HALF_UP):
        return f"US$ {valor:z,.2f}"


def cortar(ficha: str) -> str:
    if len(ficha) <= MAX_FICHA:
        return ficha
    return ficha[: MAX_FICHA + 1].rsplit(maxsplit=1)[0][:MAX_FICHA]


def dados_do_pedido(pedido: PedidoDoBriefing) -> dict[str, Any]:
    dados = pedido.model_dump(mode="json", exclude_none=True, exclude={"dono"})
    for campo in ("valor_sem_taxas_usd", "valor_cobrado_usd"):
        if campo in dados:
            dados[campo] = em_dolar(getattr(pedido, campo))
    return dados


def dados_para_o_modelo(briefing: Briefing) -> dict[str, Any]:
    dados = briefing.model_dump(
        mode="json",
        exclude_none=True,
        exclude={"personalizacao", "oferta", "pedidos", "ficha_do_produto", "pedido_a_cancelar"},
    )
    dados["cliente"] = NOME_DO_CLIENTE
    for campo in ("mensagens_do_cliente", "respostas_da_equipe"):
        if campo in dados:
            dados[campo] = sem_contato(dados[campo], briefing.cliente, NOME_DO_CLIENTE)
    if briefing.pedidos:
        dados["pedidos"] = [dados_do_pedido(pedido) for pedido in briefing.pedidos]
    if indicado := pedido_indicado(briefing):
        dados["pedido_a_cancelar"] = indicado.codigo
    if oferta := briefing.oferta:
        pedido = pedido_da_oferta(briefing)
        dados["oferta"] = {
            **({"pedido": pedido.codigo} if pedido else {}),
            "percentual": f"{(oferta.percentual * 100).normalize():f}%",
            "valor": em_dolar(oferta.valor_usd),
            "valor_do_produto_usado_como_base": em_dolar(oferta.base_usd),
        }
    if briefing.ficha_do_produto:
        dados["ficha_do_produto"] = cortar(briefing.ficha_do_produto)
    elif briefing.produto:
        dados["produto_sem_ficha"] = SEM_FICHA
    return dados


def folhas(valor: Any) -> Iterator[str]:
    if isinstance(valor, dict):
        valor = list(valor.values())
    if isinstance(valor, list):
        for item in valor:
            yield from folhas(item)
    elif not isinstance(valor, bool):
        yield str(valor)


def fatos_internos(briefing: Briefing) -> str:
    dados = dados_para_o_modelo(briefing)
    for campo in (*DO_CLIENTE, "nao_dizer", "ficha_do_produto"):
        dados.pop(campo, None)
    return "\n".join(folhas(dados))
