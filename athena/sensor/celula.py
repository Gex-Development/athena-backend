import re
from collections.abc import Sequence
from functools import cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from athena.sensor.catalogo import DIR_CATALOGO, ler_yaml
from athena.sensor.estado import Msg, limpar, montar
from athena.sensor.faixas import Cortes
from athena.sensor.marcas import PerguntaJev

CODIGO = "CEL"
ARQUIVO = DIR_CATALOGO / "celula.yaml"
ENCAMINHADA = re.compile(
    r"(?im)^[>\s]*(?:begin forwarded message:|-{2,}\s*forwarded message\s*-{2,}"
    r"|in[ií]cio da mensagem encaminhada:|-{2,}\s*mensagem encaminhada\s*-{2,})\s*$"
)
CAMPO = re.compile(r"(?im)^\s*(?:from|de|subject|assunto|date|data|to|para|cc):.*$")
CITACAO = re.compile(r"(?m)^[ \t]*(?:>[ \t]?)+")


class PerguntaDaCelula(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tipo: Literal["choice"]
    instrucao: str
    criterios: dict[str, str]
    cortes: Cortes

    def para_jev(self) -> PerguntaJev:
        return PerguntaJev(self.tipo, self.instrucao, self.criterios)


@cache
def pergunta_da_celula() -> PerguntaDaCelula:
    return PerguntaDaCelula.model_validate(ler_yaml(ARQUIVO))


def abrir_encaminhada(texto: str) -> str:
    achado = ENCAMINHADA.search(texto)
    if not achado:
        return texto
    antes, depois = texto[: achado.start()], texto[achado.end() :]
    return f"{antes}\n{CAMPO.sub('', CITACAO.sub('', depois))}"


def falas_do_cliente(mensagens: Sequence[Msg]) -> list[Msg]:
    do_cliente = (m for m in mensagens if m.autor == "cliente")
    abertas = [Msg(m.autor, m.em_utc, abrir_encaminhada(m.texto)) for m in do_cliente]
    return [m for m in abertas if limpar(m.texto)]


def estado_da_celula(falas: Sequence[Msg], canal: str) -> dict[str, Any]:
    return montar(falas[-1:], None, canal)
