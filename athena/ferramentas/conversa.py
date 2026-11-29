from collections.abc import Iterable

from athena.ferramentas.contratos import Fala
from athena.sensor.estado import Msg


def mensagens_em_ordem(falas: Iterable[Fala]) -> list[Msg]:
    em_ordem = sorted(falas, key=lambda fala: fala.em_utc)
    return [Msg(fala.autor, fala.em_utc.isoformat(), fala.texto) for fala in em_ordem]
