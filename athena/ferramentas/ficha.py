from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

from athena.ferramentas.contratos import Desfecho, EntradaFicha, FichaPedido, SaidaFicha
from athena.identificacao.janela import GARANTIA, NOVA_YORK, normalizar_codigo
from athena.identificacao.pedidos import Chaves, Estorno, FontePedidos, Grupo, Indice, Item

ZERO = Decimal(0)
PARTE_TOTAL = Decimal("0.995")
RESTOCKING = (Decimal("0.79"), Decimal("0.81"))


def codigo_da(linha: Item | Estorno) -> str:
    return normalizar_codigo(linha.codigo or "")


def codigos_do_pedido(grupo: Grupo) -> set[str]:
    dos_itens = {codigo_da(item) for item in grupo.itens}
    return (dos_itens | {normalizar_codigo(c) for c in grupo.codigos}) - {""}


def codigos_somados(grupo: Grupo, codigo: str) -> set[str]:
    pedidos = codigos_do_pedido(grupo)
    return pedidos & {codigo} or pedidos


def itens_do_codigo(grupo: Grupo, codigo: str) -> list[Item]:
    grupo_todo = codigo not in codigos_do_pedido(grupo)
    return [item for item in grupo.itens if grupo_todo or codigo_da(item) == codigo]


def estornos_do_codigo(grupo: Grupo, codigo: str) -> list[Estorno]:
    outros = codigos_do_pedido(grupo) - codigos_somados(grupo, codigo)
    return [estorno for estorno in grupo.estornos if codigo_da(estorno) not in outros]


def base_incompleta(grupo: Grupo, codigo: str, itens: Sequence[Item]) -> bool:
    sem_dono = any(not codigo_da(item) and item not in itens for item in grupo.itens)
    sem_item = codigos_somados(grupo, codigo) - {codigo_da(item) for item in itens}
    return sem_dono or bool(sem_item) or not itens or not all(map(base_conhecida, itens))


def base_conhecida(item: Item) -> bool:
    return item.sem_taxas_usd is not None and 0 <= item.sem_taxas_usd <= item.cobrado_usd


def base_do_item(item: Item) -> Decimal:
    return (item.sem_taxas_usd or ZERO) if base_conhecida(item) else item.cobrado_usd


def desfecho_do_dinheiro(cobrado: Decimal, estornos: Sequence[Estorno]) -> Desfecho:
    return desfecho_do_valor(cobrado, sum((e.total_usd for e in estornos), ZERO))


def desfecho_do_valor(cobrado: Decimal, estornado: Decimal) -> Desfecho:
    parte = estornado / cobrado if cobrado > 0 else ZERO
    if parte >= PARTE_TOTAL:
        return "estorno_total"
    if RESTOCKING[0] <= parte <= RESTOCKING[1]:
        return "estorno_com_restocking"
    return "estorno_parcial" if estornado > 0 else "sem_estorno"


def fim_da_garantia(comprado_em: datetime) -> date | None:
    try:
        return comprado_em.astimezone(NOVA_YORK).date() + GARANTIA
    except OverflowError:
        return None


def montar_ficha(grupo: Grupo, codigo: str) -> FichaPedido:
    itens = itens_do_codigo(grupo, codigo)
    estornos = estornos_do_codigo(grupo, codigo)
    cobrado = sum((item.cobrado_usd for item in itens), ZERO)
    comprado_em = min((item.comprado_em for item in itens), default=grupo.comprado_em)
    em_disputa = any(estorno.disputa for estorno in grupo.estornos)
    contadas = [item.unidades for item in itens if item.unidades is not None]
    return FichaPedido(
        codigo=codigo,
        plataforma=grupo.gateway,
        valor_sem_taxas_usd=sum((base_do_item(item) for item in itens), ZERO),
        base_incompleta=base_incompleta(grupo, codigo, itens),
        valor_cobrado_usd=cobrado,
        estornado_usd=sum((e.total_usd for e in estornos), ZERO),
        desfecho="disputa" if em_disputa else desfecho_do_dinheiro(cobrado, estornos),
        garantia_ate=fim_da_garantia(comprado_em),
        unidades=sum(contadas) if itens and len(contadas) == len(itens) else None,
    )


def grupos_do_codigo(entrada: EntradaFicha, fonte: FontePedidos) -> list[Grupo]:
    codigo = normalizar_codigo(entrada.codigo)
    if not codigo:
        return []
    achados = Indice(fonte.buscar(Chaves(codigos=frozenset({codigo})))).do_codigo(codigo)
    return [g for g in achados if entrada.plataforma in (None, g.gateway)]


def lake_ficha_pedido(entrada: EntradaFicha, fonte: FontePedidos) -> SaidaFicha:
    grupos = grupos_do_codigo(entrada, fonte)
    if len(grupos) == 1:
        codigo = normalizar_codigo(entrada.codigo)
        return SaidaFicha(status="encontrada", ficha=montar_ficha(grupos[0], codigo))
    return SaidaFicha(status="ambigua" if grupos else "nao_encontrada")
