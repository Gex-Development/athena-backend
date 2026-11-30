from datetime import UTC, datetime
from typing import Protocol

from athena.ferramentas.contratos import EntradaRastreio, SaidaRastreio
from athena.identificacao.janela import normalizar_codigo

SEM_DATA = datetime.min.replace(tzinfo=UTC)


class FonteRastreios(Protocol):
    def rastreios(self, codigo: str, plataforma: str) -> SaidaRastreio: ...


def lake_rastreio(entrada: EntradaRastreio, fonte: FonteRastreios) -> SaidaRastreio:
    codigo = normalizar_codigo(entrada.codigo)
    if not codigo:
        return SaidaRastreio(situacao="pedido_nao_achado")
    saida = fonte.rastreios(codigo, entrada.plataforma)
    achados = saida.rastreios
    unicos = [r for i, r in enumerate(achados) if r not in achados[:i]]
    ordem = sorted(unicos, key=lambda r: r.enviado_em or SEM_DATA, reverse=True)
    return SaidaRastreio(situacao=saida.situacao, rastreios=ordem)
