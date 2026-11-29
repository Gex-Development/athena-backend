from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from athena.ferramentas.contratos import EntradaRastreio, Rastreio, SaidaRastreio
from athena.identificacao.janela import normalizar_codigo

SEM_DATA = datetime.min.replace(tzinfo=UTC)


class FonteRastreios(Protocol):
    def rastreios(self, codigo: str, plataforma: str) -> Sequence[Rastreio]: ...


def lake_rastreio(entrada: EntradaRastreio, fonte: FonteRastreios) -> SaidaRastreio:
    codigo = normalizar_codigo(entrada.codigo)
    if not codigo:
        return SaidaRastreio(rastreios=[])
    achados = fonte.rastreios(codigo, entrada.plataforma)
    unicos = [r for i, r in enumerate(achados) if r not in achados[:i]]
    return SaidaRastreio(
        rastreios=sorted(unicos, key=lambda r: r.enviado_em or SEM_DATA, reverse=True)
    )
