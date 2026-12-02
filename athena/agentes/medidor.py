import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from athena.eventos.medicao import Medicao
from athena.ia.openrouter import ErroBloqueante, ErroEstadoGrande, ErroModelo, ErroTempo
from athena.sensor.consulta import Sensor
from athena.sensor.jev import MODELO
from athena.sensor.marcas import Marca, PerguntaJev

SEM_COBRANCA = (ErroBloqueante, ErroEstadoGrande, ErroTempo)

type Gasto = tuple[float | None, str | None]


def acertar(medicao: Medicao, antes: str | None, gasto: Gasto | None) -> None:
    if medicao.duracao_ms is not None:
        return
    medicao.chamadas_ia -= 1
    medicao.sem_custo -= 1
    medicao.modelo = antes
    if gasto:
        medicao.somar_ia(*gasto)


def gasto_da_falha(falha: ErroModelo, modelo: str) -> Gasto | None:
    de_graca = isinstance(falha, SEM_COBRANCA) and not hasattr(falha, "custo_usd")
    return None if de_graca else (getattr(falha, "custo_usd", None), modelo)


def contar[T](
    medicao: Medicao, modelo: str, chamar: Callable[[], T], gasto_de: Callable[[T], Gasto | None]
) -> T:
    if medicao.duracao_ms is not None:
        raise ErroTempo("o passo já terminou")
    antes = medicao.modelo
    medicao.somar_ia(None, modelo)
    try:
        lida = chamar()
    except ErroModelo as falha:
        acertar(medicao, antes, gasto_da_falha(falha, modelo))
        raise
    acertar(medicao, antes, gasto_de(lida))
    return lida


@dataclass(frozen=True, kw_only=True)
class SensorMedido(Sensor):
    medicao: Medicao = field(repr=False)
    fim: float = math.inf

    def ler(
        self, codigo: str, pergunta: PerguntaJev, estado: dict[str, Any], sessao: str, prazo: float
    ) -> tuple[Marca, float | None]:
        return super().ler(codigo, pergunta, estado, sessao, min(prazo, self.fim))

    def ler_no_modelo(
        self, codigo: str, pergunta: PerguntaJev, estado: dict[str, Any], sessao: str, prazo: float
    ) -> tuple[Marca, float | None]:
        base = super()
        return contar(
            self.medicao,
            MODELO,
            lambda: base.ler_no_modelo(codigo, pergunta, estado, sessao, prazo),
            lambda lida: (lida[1], MODELO),
        )


def medido(sensor: Sensor, medicao: Medicao, fim: float = math.inf) -> SensorMedido:
    return SensorMedido(**vars(sensor), medicao=medicao, fim=fim)
