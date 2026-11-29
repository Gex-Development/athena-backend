import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from athena.ferramentas.contratos import Confianca
from athena.sensor.catalogo import Catalogo
from athena.sensor.encolher import decidir_com_corte
from athena.sensor.faixas import Cortes, faixa

TENTATIVAS = 2
ESPERA = 12.0
ORCAMENTO = 26.0


@dataclass(frozen=True)
class Resposta:
    opcao: str | None
    confianca: Confianca
    custo_usd: float | None


@dataclass(frozen=True)
class Sensor:
    catalogo: Catalogo
    ler_cortes: Callable[[], Mapping[str, Cortes]]
    chave: str | None = field(repr=False)
    cliente: httpx.Client | None = None

    def abrir(self, conversa_id: int, estado: dict[str, Any]) -> Consulta:
        prazo = time.monotonic() + ORCAMENTO
        return Consulta(self, f"conv-{conversa_id}", estado, self.ler_cortes(), prazo)


@dataclass(frozen=True)
class Consulta:
    sensor: Sensor
    sessao: str
    estado: dict[str, Any] = field(repr=False)
    cortes: Mapping[str, Cortes]
    prazo: float

    def perguntar(self, codigo: str) -> Resposta:
        pergunta = self.sensor.catalogo.perguntas.get(codigo)
        if pergunta is None:
            raise ValueError("pergunta fora do catálogo")
        cortes = self.cortes.get(codigo, pergunta.cortes)
        leitura = decidir_com_corte(
            self.estado,
            {codigo: pergunta.para_jev()},
            sessao=self.sessao,
            chave=self.sensor.chave,
            cliente=self.sensor.cliente,
            tentativas=TENTATIVAS,
            espera=ESPERA,
            prazo=self.prazo,
        )
        marca = leitura.marcas[codigo]
        return Resposta(
            marca.resposta, faixa(marca.tipo, marca.confianca, cortes), leitura.custo_usd
        )
