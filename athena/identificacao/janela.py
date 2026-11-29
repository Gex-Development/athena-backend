import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

NOVA_YORK = ZoneInfo("America/New_York")
GARANTIA = timedelta(days=60)
LEVA = timedelta(days=7)
CORTE_VINCULO = 0.5
SUFIXO_RENOVACAO = re.compile(r"-[BL]\d+$", re.IGNORECASE)

Regra = Literal[
    "citado",
    "perto_do_citado",
    "unico_do_cliente",
    "na_janela_confirmado",
    "na_duvida_todos",
    "confirmado_antigo",
    "mais_recente",
]


@dataclass(frozen=True)
class Compra:
    gateway: str
    id_grupo: str = field(repr=False)
    comprada_em: datetime
    codigos: tuple[str, ...] = field(default=(), repr=False)
    produto: str | None = None


@dataclass(frozen=True)
class CompraNoCaso:
    compra: Compra
    regra: Regra
    fora_da_garantia: bool = False
    prob_vinculo: float | None = None


Perguntar = Callable[[Compra], float]


def normalizar_codigo(codigo: str) -> str:
    limpo = re.sub(r"[\s#]+", "", codigo).strip(".,;:").upper()
    return SUFIXO_RENOVACAO.sub("", limpo)


def na_garantia(compra: Compra, primeira_mensagem: datetime) -> bool:
    dia_da_compra = compra.comprada_em.astimezone(NOVA_YORK).date()
    return primeira_mensagem.astimezone(NOVA_YORK).date() - dia_da_compra <= GARANTIA


def citada(compra: Compra, citados: set[str]) -> bool:
    return any(normalizar_codigo(c) in citados for c in (*compra.codigos, compra.id_grupo))


def confirmadas(
    compras: Sequence[Compra], perguntar: Perguntar, regra: Regra, fora: bool
) -> tuple[list[CompraNoCaso], list[CompraNoCaso]]:
    respostas = [(compra, perguntar(compra)) for compra in compras]
    todas = [CompraNoCaso(compra, regra, fora, prob) for compra, prob in respostas]
    return [c for c in todas if (c.prob_vinculo or 0) >= CORTE_VINCULO], todas


def escolher_da_janela(
    compras: Sequence[Compra], perguntar: Perguntar, ja_tem_citada: bool
) -> list[CompraNoCaso]:
    aceitas, todas = confirmadas(compras, perguntar, "na_janela_confirmado", False)
    if aceitas or ja_tem_citada:
        return aceitas
    return [CompraNoCaso(c.compra, "na_duvida_todos", False, c.prob_vinculo) for c in todas]


def escolher_das_antigas(compras: Sequence[Compra], perguntar: Perguntar) -> list[CompraNoCaso]:
    aceitas, todas = confirmadas(compras, perguntar, "confirmado_antigo", True)
    if aceitas:
        return aceitas
    recente = max(todas, key=lambda c: (c.compra.comprada_em, c.compra.id_grupo))
    return [CompraNoCaso(recente.compra, "mais_recente", True, recente.prob_vinculo)]


def aplicar_janela(
    compras: Sequence[Compra],
    primeira_mensagem: datetime,
    perguntar: Perguntar,
    codigos_citados: Iterable[str] = (),
) -> list[CompraNoCaso]:
    citados = {normalizar_codigo(codigo) for codigo in codigos_citados} - {""}
    fora = {c: not na_garantia(c, primeira_mensagem) for c in compras}
    das_citadas = [c for c in compras if citada(c, citados)]
    entram = [CompraNoCaso(c, "citado", fora[c]) for c in das_citadas]
    restantes = []
    for compra in compras:
        if compra in das_citadas or compra.comprada_em > primeira_mensagem:
            continue
        if any(abs(compra.comprada_em - c.comprada_em) <= LEVA for c in das_citadas):
            entram.append(CompraNoCaso(compra, "perto_do_citado", fora[compra]))
        else:
            restantes.append(compra)
    if not entram and len(restantes) == 1:
        unica = restantes[0]
        return [CompraNoCaso(unica, "unico_do_cliente", fora[unica])]
    na_janela = [c for c in restantes if not fora[c]]
    if na_janela:
        entram += escolher_da_janela(na_janela, perguntar, bool(entram))
    elif restantes and not entram:
        entram = escolher_das_antigas(restantes, perguntar)
    return sorted(entram, key=lambda c: compras.index(c.compra))
