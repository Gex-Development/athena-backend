import asyncio
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from agno.workflow import Step, StepInput, StepOutput
from agno.workflow.types import HumanReview, OnError
from pydantic import BaseModel

from athena.agentes.modelos import Entrada
from athena.eventos.medicao import Medicao, Passo
from athena.eventos.registro import TipoEvento

logger = logging.getLogger("athena.fluxo")
FALHAS = (asyncio.CancelledError, Exception)

type Resumo = tuple[TipoEvento, dict[str, Any]]


class FalhaDoPasso(Exception):
    def __init__(self, passo: Passo, erro: str) -> None:
        super().__init__(f"{passo.value}:{erro}")
        self.passo = passo
        self.erro = erro
        self.grave: bool | None = None


class Contexto:
    def __init__(self, dados: StepInput) -> None:
        self._dados = dados

    @property
    def entrada(self) -> Entrada:
        if not isinstance(self._dados.input, Entrada):
            raise FalhaDoPasso(Passo.ENTRADA, "EntradaInvalida")
        return self._dados.input

    def ler[S: BaseModel](self, passo: Passo, tipo: type[S]) -> S:
        saida = self._dados.get_step_output(passo.value)
        if saida is None or not saida.success or not isinstance(saida.content, tipo):
            raise FalhaDoPasso(passo, "SemSaida")
        return saida.content


def interrompida() -> bool:
    tarefa = asyncio.current_task()
    return tarefa is not None and tarefa.cancelling() > 0


@dataclass(frozen=True)
class Etapa[S: BaseModel]:
    passo: Passo
    segundos: float
    saida: type[S]
    executar: Callable[[Contexto, Medicao], Awaitable[S]]
    resumo: Callable[[S], Resumo] = lambda _: (TipoEvento.PASSO, {})
    para: Callable[[S], bool] = lambda _: False

    def __post_init__(self) -> None:
        if not 0 < self.segundos < math.inf:
            raise ValueError("o prazo do passo precisa ser um número finito maior que zero")


class Execucao:
    def __init__(
        self,
        versao_catalogo: str,
        anotar: Callable[[Medicao], Awaitable[object]],
        ultima: bool = False,
    ) -> None:
        self.versao_catalogo = versao_catalogo
        self.anotar = anotar
        self.ultima = ultima
        self.falha: FalhaDoPasso | None = None

    def medir(self, passo: Passo, entrada: Entrada) -> Medicao:
        return Medicao(
            passo=passo,
            versao_catalogo=self.versao_catalogo,
            conversa_id=entrada.mensagem.conversa_id,
            contato_id=entrada.mensagem.contato_id,
        )

    async def anotar_passo(self, medicao: Medicao, entrada: Entrada) -> bool:
        medicao.dados |= {
            "fila": entrada.fila_id,
            "tentativa": entrada.tentativa,
            "canal": entrada.canal.value,
        }
        try:
            return await self.anotar(medicao) is not None
        except Exception as falha:
            logger.error("Passo %s sem evento (%s)", medicao.passo.value, type(falha).__name__)
            return False

    async def anotar_interrompido(self, medicao: Medicao, entrada: Entrada) -> None:
        if not medicao.chamadas_ia:
            return
        custo = self.medir(medicao.passo, entrada)
        custo.dados = {"interrompido": True}
        custo.chamadas_ia, custo.sem_custo = medicao.chamadas_ia, medicao.sem_custo
        custo.custo_usd, custo.modelo = medicao.custo_usd, medicao.modelo
        await self.anotar_passo(custo, entrada)

    def culpar(self, passo: Passo, erro: str) -> FalhaDoPasso:
        falhou = FalhaDoPasso(passo, erro)
        self.falha = self.falha or falhou
        return falhou

    async def rodar[S: BaseModel](self, etapa: Etapa[S], contexto: Contexto) -> StepOutput:
        entrada = contexto.entrada
        medicao = self.medir(etapa.passo, entrada)
        falhou = None
        try:
            with medicao:
                async with asyncio.timeout(etapa.segundos) as prazo:
                    saida = await etapa.executar(contexto, medicao)
                if interrompida():
                    raise asyncio.CancelledError
                if prazo.expired():
                    raise TimeoutError
                if not isinstance(saida, etapa.saida):
                    raise TypeError(etapa.passo.value)
                tipo, dados = etapa.resumo(saida)
                medicao.tipo, medicao.dados = TipoEvento(tipo), {**dados}
                parar = etapa.para(saida)
        except FalhaDoPasso as anterior:
            if not medicao.chamadas_ia:
                raise anterior from None
            falhou = anterior
        except FALHAS as falha:
            if interrompida():
                await self.anotar_interrompido(medicao, entrada)
                raise asyncio.CancelledError from None
            falhou = self.culpar(etapa.passo, type(falha).__name__)
        if falhou:
            medicao.falha["grave"] = medicao.falha["grave"] or self.ultima
        gravando = asyncio.ensure_future(self.anotar_passo(medicao, entrada))
        try:
            await asyncio.shield(gravando)
        finally:
            anotado = await gravando
            if falhou:
                falhou.grave = medicao.falha["grave"] if anotado else None
        if falhou:
            raise falhou from None
        return StepOutput(content=saida, stop=parar)

    def montar[S: BaseModel](self, etapa: Etapa[S]) -> Step:
        async def executar(dados: StepInput) -> StepOutput:
            return await self.rodar(etapa, Contexto(dados))

        return Step(
            name=etapa.passo.value,
            step_id=etapa.passo.value,
            executor=executar,
            max_retries=0,
            human_review=HumanReview(on_error=OnError.fail),
        )
