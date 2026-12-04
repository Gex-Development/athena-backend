import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from athena.ferramentas.contratos import Confianca
from athena.sensor.catalogo import Catalogo
from athena.sensor.encolher import decidir_com_corte
from athena.sensor.faixas import Cortes, faixa
from athena.sensor.marcas import Marca, PerguntaJev
from athena.sensor.memoria import Memoria, chave_da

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
    memoria: Memoria | None = None

    def abrir(self, conversa_id: int, estado: dict[str, Any]) -> Consulta:
        prazo = time.monotonic() + ORCAMENTO
        return Consulta(self, f"conv-{conversa_id}", estado, self.ler_cortes(), prazo)

    def ler(
        self, codigo: str, pergunta: PerguntaJev, estado: dict[str, Any], sessao: str, prazo: float
    ) -> tuple[Marca, float | None]:
        memoria = self.memoria
        chave = chave_da(self.catalogo.versao, codigo, pergunta, estado) if memoria else ""
        if memoria and (guardada := memoria.lembrar(chave)):
            return guardada, 0.0
        marca, custo = self.ler_no_modelo(codigo, pergunta, estado, sessao, prazo)
        if memoria and marca.descarte is None:
            marca = memoria.guardar(chave, marca)
        return marca, custo

    def ler_no_modelo(
        self, codigo: str, pergunta: PerguntaJev, estado: dict[str, Any], sessao: str, prazo: float
    ) -> tuple[Marca, float | None]:
        leitura = decidir_com_corte(
            estado,
            {codigo: pergunta},
            sessao=sessao,
            chave=self.chave,
            cliente=self.cliente,
            tentativas=TENTATIVAS,
            espera=ESPERA,
            prazo=prazo,
        )
        return leitura.marcas[codigo], leitura.custo_usd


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
        return self.perguntar_avulsa(codigo, pergunta.para_jev(), cortes)

    def perguntar_avulsa(self, codigo: str, pergunta: PerguntaJev, cortes: Cortes) -> Resposta:
        marca, custo = self.sensor.ler(codigo, pergunta, self.estado, self.sessao, self.prazo)
        return Resposta(marca.resposta, faixa(marca.tipo, marca.confianca, cortes), custo)
