import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import AwareDatetime, Field

from athena.identificacao.autor import (
    FORA_DO_ATENDIMENTO,
    Autor,
    Autoria,
    NotaClassificada,
    autor_pela_nota,
)
from athena.identificacao.identificar import Identificacao
from athena.identificacao.pedidos import DoLake, Estorno, Grupo, Item

GATEWAY_COM_NOTAS = "buygoods"
MAX_COMPRAS_DETALHADAS = 15
LIMITE_USD = Decimal("99999.995")
PARTE_TOTAL = Decimal("0.99495")
RESTOCKING = (Decimal("0.78995"), Decimal("0.81005"))
TIPO_NUMERADO = re.compile(r"(upsell|up|downsell|dw)_*(\d+)")
NOME_DO_TIPO = {"upsell": "upsell", "up": "upsell", "downsell": "downsell", "dw": "downsell"}

Chave = tuple[str, str]
Devolucao = Literal[
    "nao_pedida", "pedida_sem_retorno", "rastreio_informado", "confirmada_plataforma"
]


def somar(valores: Iterable[Decimal | None]) -> Decimal | None:
    lista = list(valores)
    conhecidos = [valor for valor in lista if valor is not None]
    return sum(conhecidos, Decimal(0)) if len(conhecidos) == len(lista) else None


class ItemVendido(Item):
    cobrado_usd: Decimal | None


class EstornoDatado(Estorno):
    valor_usd: Decimal | None
    imposto_usd: Decimal | None = Decimal(0)
    feito_em: AwareDatetime | None
    autor: Autor = "sem_informacao"

    @property
    def total_usd(self) -> Decimal | None:
        return somar((self.valor_usd, self.imposto_usd))


class Venda(DoLake):
    gateway: str
    id_grupo: str = Field(repr=False)
    itens: tuple[ItemVendido, ...] = Field(min_length=1)
    estornos: tuple[EstornoDatado, ...] | None = None
    devolucao: Devolucao | None = None

    @property
    def chave(self) -> Chave:
        return self.gateway, self.id_grupo

    @property
    def comprada_em(self) -> datetime:
        return min(item.comprado_em for item in self.itens)

    @property
    def cobrado_usd(self) -> Decimal | None:
        return somar(item.cobrado_usd for item in self.itens)


class FonteVendas(Protocol):
    def buscar(self, grupos: frozenset[Chave], clientes: frozenset[str]) -> Sequence[Venda]: ...


def em_usd(valor: Decimal | None) -> float | None:
    if valor is None or abs(valor) >= LIMITE_USD:
        return None
    return float(round(valor, 2))


def dia(momento: datetime) -> str:
    return momento.astimezone(UTC).date().isoformat()


def tipo_do_item(codigo: str | None) -> str | None:
    if codigo == "front":
        return "main purchase"
    achado = TIPO_NUMERADO.fullmatch(codigo or "")
    if not achado:
        return codigo or None
    return f"{NOME_DO_TIPO[achado[1]]} {achado[2]}"


def itens_da_venda(venda: Venda) -> list[dict[str, Any]]:
    return [
        {
            "type": tipo_do_item(item.tipo),
            "product": item.produto,
            "amount_usd": em_usd(item.cobrado_usd),
            "date": dia(item.comprado_em),
            "traffic_source": item.fonte_trafego,
        }
        for item in sorted(venda.itens, key=lambda i: i.comprado_em)
    ]


def desfecho(
    cobrado: Decimal | None, estornado: Decimal | None, disputa: bool | None
) -> str | None:
    if disputa:
        return "disputa"
    if disputa is None or estornado is None:
        return None
    if estornado <= 0:
        return "sem_estorno"
    if cobrado is None or cobrado <= 0:
        return None
    if estornado >= PARTE_TOTAL * cobrado:
        return "estorno_total"
    if RESTOCKING[0] * cobrado <= estornado <= RESTOCKING[1] * cobrado:
        return "estorno_com_restocking"
    return "estorno_parcial"


def em_disputa(estornos: Sequence[EstornoDatado]) -> bool | None:
    if any(estorno.disputa for estorno in estornos):
        return True
    return False if all(estorno.tipo for estorno in estornos) else None


def reembolsado_antes(
    cobrado: Decimal | None, estornos: Sequence[EstornoDatado], primeira_mensagem: datetime
) -> bool | None:
    antes = [e for e in estornos if e.feito_em and e.feito_em < primeira_mensagem]
    if any(e.autor not in FORA_DO_ATENDIMENTO for e in antes):
        return False
    sem_data = [e for e in estornos if e.feito_em is None]
    somaveis = [e for e in sem_data if e.autor in FORA_DO_ATENDIMENTO]
    if not (antes or somaveis):
        return False
    if cobrado is None or cobrado <= 0:
        return None
    totais = [e.total_usd for e in antes]
    conhecido = sum((total for total in totais if total is not None), Decimal(0))
    if conhecido >= PARTE_TOTAL * cobrado:
        return True if len(somaveis) == len(sem_data) else None
    incertos = [e.total_usd for e in somaveis]
    possivel = sum((total for total in incertos if total is not None), conhecido)
    if None in totais or None in incertos or possivel >= PARTE_TOTAL * cobrado:
        return None
    return False


def codigos_com_nota(vendas: Iterable[Venda]) -> frozenset[str]:
    return frozenset(
        estorno.codigo
        for venda in vendas
        if venda.gateway == GATEWAY_COM_NOTAS
        for estorno in venda.estornos or ()
        if estorno.codigo and estorno.codigo.strip()
    )


def com_autores(venda: Venda, notas: Sequence[NotaClassificada]) -> Venda:
    da_venda = notas if venda.gateway == GATEWAY_COM_NOTAS else ()

    def autor(estorno: EstornoDatado) -> Autor:
        pela_nota = autor_pela_nota(estorno.codigo, estorno.feito_em, da_venda)
        return pela_nota or ("disputa" if estorno.disputa else "sem_informacao")

    estornos = [e.model_copy(update={"autor": autor(e)}) for e in venda.estornos or ()]
    return venda.model_copy(update={"estornos": venda.estornos and tuple(estornos)})


def dinheiro(venda: Venda | None, primeira_mensagem: datetime) -> dict[str, Any]:
    cobrado = venda.cobrado_usd if venda else None
    estornado = disputa = antes = None
    if venda and venda.estornos is not None:
        estornado = somar(estorno.total_usd for estorno in venda.estornos)
        disputa = em_disputa(venda.estornos)
        antes = reembolsado_antes(cobrado, venda.estornos, primeira_mensagem)
    return {
        "charged_usd": em_usd(cobrado),
        "refunded_usd": em_usd(estornado),
        "status": desfecho(cobrado, estornado, disputa),
        "dispute": disputa,
        "refund_done_before_contact": antes,
    }


def pedido_do_caso(
    grupo: Grupo, venda: Venda | None, primeira_mensagem: datetime
) -> dict[str, Any]:
    comprado_em = venda.comprada_em if venda else grupo.comprado_em
    dias = (primeira_mensagem.astimezone(UTC).date() - comprado_em.astimezone(UTC).date()).days
    return {
        "platform": grupo.gateway,
        "purchase_date": dia(comprado_em),
        "days_before_first_customer_message": (
            min(dias, -1) if comprado_em > primeira_mensagem else dias
        ),
        "items": itens_da_venda(venda) if venda else None,
        **dinheiro(venda, primeira_mensagem),
        "return_status": venda.devolucao if venda else None,
    }


def historico(vendas: Iterable[Venda], do_caso: frozenset[Chave]) -> dict[str, Any]:
    em_ordem = sorted(vendas, key=lambda v: (v.comprada_em, *v.chave))
    fontes = {item.fonte_trafego for venda in em_ordem for item in venda.itens}
    return {
        "first_purchase": dia(em_ordem[0].comprada_em),
        "orders": len(em_ordem),
        "total_spent_usd": em_usd(somar(venda.cobrado_usd for venda in em_ordem)),
        "traffic_sources": sorted(fonte for fonte in fontes if fonte),
        "recent_orders": [
            {
                "platform": venda.gateway,
                "linked": venda.chave in do_caso,
                "date": dia(venda.comprada_em),
                "items": itens_da_venda(venda),
            }
            for venda in em_ordem[-MAX_COMPRAS_DETALHADAS:]
        ],
    }


def montar_resumo(
    identificacao: Identificacao,
    primeira_mensagem: datetime,
    fonte: FonteVendas,
    autoria: Autoria | None = None,
) -> dict[str, Any]:
    if primeira_mensagem.utcoffset() is None:
        raise ValueError("a data da primeira mensagem precisa ter fuso")
    grupos = [pedido.grupo for pedido in identificacao.pedidos]
    do_caso = frozenset(grupo.chave for grupo in grupos)
    clientes = frozenset((*identificacao.clientes, *(g.id_cliente for g in grupos))) - {""}
    if not (grupos or clientes):
        return {"identified": False, "reason": identificacao.status}
    vendas = {venda.chave: venda for venda in fonte.buscar(do_caso, clientes)}
    resumo: dict[str, Any] = {"identified": False, "reason": identificacao.status}
    if grupos:
        codigos = codigos_com_nota(v for chave, v in vendas.items() if chave in do_caso)
        notas = autoria.notas(codigos) if autoria else ()
        vendas = {chave: com_autores(venda, notas) for chave, venda in vendas.items()}
        pedidos = [pedido_do_caso(g, vendas.get(g.chave), primeira_mensagem) for g in grupos]
        resumo = {"identified": True, "orders": pedidos}
    if vendas:
        resumo["customer_purchase_history"] = historico(vendas.values(), do_caso)
    return resumo
