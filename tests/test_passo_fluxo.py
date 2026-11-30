import asyncio
import contextlib
import logging
import traceback

import pytest
from agno.workflow import Parallel, Workflow

from athena.agentes.modelos import Avaliacao, SaidaGuarda
from athena.agentes.passo import Etapa, Execucao, FalhaDoPasso
from athena.eventos.medicao import Passo
from athena.eventos.registro import TipoEvento, preparar
from athena.ia.openrouter import ErroZDR
from tests.fluxo_falso import TEXTO, entrada

PASSOU = SaidaGuarda(barrada=False)


class Trilha(list):
    async def anotar(self, medicao):
        preparar(medicao.completo())
        self.append(medicao)
        return len(self)

    @property
    def resumo(self):
        return [(m.passo.value, m.tipo.value) for m in self]


def etapa(passo=Passo.GUARDA, saida=PASSOU, segundos=5.0, **campos):
    async def executar(_, medicao):
        if isinstance(saida, BaseException):
            medicao.somar_ia(0.01, "typesafe/jev")
            raise saida
        return saida

    return Etapa(passo, segundos, SaidaGuarda, campos.pop("executar", executar), **campos)


def rodar(*etapas, trilha=None, conversa=None):
    trilha = Trilha() if trilha is None else trilha
    execucao = Execucao("v3.4", trilha.anotar)
    fluxo = Workflow(steps=[*map(execucao.montar, etapas)], db=None, telemetry=False)
    resultado = asyncio.run(fluxo.arun(conversa or entrada()))
    return resultado, execucao, trilha


def test_saida_tipada_chega_inteira_ao_proximo_passo():
    vistas = []

    async def ler(contexto, _):
        vistas.append((contexto.ler(Passo.GUARDA, SaidaGuarda), contexto.entrada.mensagem_id))
        return PASSOU

    _, _, trilha = rodar(etapa(), etapa(Passo.RISCO, executar=ler))

    assert vistas == [(PASSOU, 900)]
    assert trilha.resumo == [("guarda", "passo"), ("risco", "passo")]
    dados = {"passo": "guarda", "contato": 12, "fila": 5, "tentativa": 1, "canal": "email"}
    assert trilha[0].completo() == dados
    assert (trilha[0].conversa_id, trilha[0].versao_catalogo) == (77, "v3.4")


@pytest.mark.parametrize("engole", [False, True])
def test_tempo_esgotado_vira_falha_do_passo_com_evento(engole):
    async def demorar(*_):
        with contextlib.suppress(asyncio.CancelledError if engole else KeyError):
            await asyncio.sleep(5)
        return PASSOU

    trilha = Trilha()
    with pytest.raises(FalhaDoPasso, match="^guarda:TimeoutError$"):
        rodar(etapa(segundos=0.05, executar=demorar), etapa(Passo.RISCO), trilha=trilha)

    assert trilha.resumo == [("guarda", "falhou")]
    assert (trilha[0].completo()["erro"], trilha[0].completo()["fila"]) == ("TimeoutError", 5)


@pytest.mark.parametrize("segundos", [0, -1, float("nan"), float("inf")])
def test_prazo_que_nao_limita_o_passo_e_recusado(segundos):
    with pytest.raises(ValueError, match="prazo do passo"):
        etapa(segundos=segundos)


@pytest.mark.parametrize("saida", [None, Avaliacao.model_construct(), "texto solto"])
def test_saida_de_outro_tipo_falha(saida):
    with pytest.raises(FalhaDoPasso, match="^guarda:TypeError$"):
        rodar(etapa(saida=saida))


@pytest.mark.parametrize(("erro", "grave"), [(ValueError, False), (ErroZDR, True)])
def test_falha_roda_uma_vez_guarda_o_custo_e_nao_mostra_texto(caplog, capsys, erro, grave):
    trilha = Trilha()
    with caplog.at_level(logging.DEBUG), pytest.raises(FalhaDoPasso) as falha:
        rodar(etapa(saida=erro(TEXTO)), trilha=trilha)

    assert str(falha.value) == f"guarda:{erro.__name__}"
    assert trilha.resumo == [("guarda", "falhou")]
    assert (trilha[0].completo()["custoUsd"], trilha[0].completo()["grave"]) == (0.01, grave)
    saida = capsys.readouterr()
    for onde in (caplog.text, saida.out, saida.err, *traceback.format_exception(falha.value)):
        assert TEXTO not in onde


@pytest.mark.parametrize("pagas", [0, 1])
def test_leitura_que_falha_nao_perde_o_custo_nem_mostra_o_erro_de_antes(pagas):
    async def ler(contexto, medicao):
        for _ in range(pagas):
            medicao.somar_ia(0.02, "typesafe/jev")
        try:
            raise ValueError(TEXTO)
        except ValueError:
            contexto.ler(Passo.OFERTA, SaidaGuarda)

    trilha = Trilha()
    with pytest.raises(FalhaDoPasso, match="^oferta:SemSaida$") as falha:
        rodar(etapa(executar=ler), trilha=trilha)

    assert TEXTO not in "".join(traceback.format_exception(falha.value))
    assert [(m.tipo.value, m.custo_usd) for m in trilha] == [("falhou", 0.02)] * pagas


def test_falha_de_um_ramo_nao_derruba_o_irmao_e_o_culpado_e_a_origem():
    async def devagar(*_):
        await asyncio.sleep(0.05)
        return PASSOU

    async def falhar_depois(*_):
        raise KeyError(await devagar())

    async def ler(contexto, _):
        assert contexto.ler(Passo.PEDIDO, SaidaGuarda) == PASSOU
        with pytest.raises(FalhaDoPasso, match="^pedido:SemSaida$"):
            contexto.ler(Passo.PEDIDO, Avaliacao)
        contexto.ler(Passo.CLASSIFICACAO, SaidaGuarda)
        return PASSOU

    class Lenta(Trilha):
        async def anotar(self, medicao):
            await asyncio.sleep(0.2 if medicao.passo == Passo.CLASSIFICACAO else 0)
            return await super().anotar(medicao)

    trilha = Lenta()
    execucao = Execucao("v3.4", trilha.anotar)
    ramos = [
        etapa(Passo.CLASSIFICACAO, RuntimeError(TEXTO)),
        etapa(Passo.PEDIDO, executar=devagar),
        etapa(Passo.OFERTA, executar=falhar_depois),
    ]
    passos = [
        Parallel(*map(execucao.montar, ramos)),
        execucao.montar(etapa(Passo.RISCO, executar=ler)),
    ]
    with pytest.raises(FalhaDoPasso, match="^classificacao:SemSaida$"):
        asyncio.run(Workflow(steps=passos, db=None, telemetry=False).arun(entrada()))

    esperado = [("classificacao", "falhou"), ("oferta", "falhou"), ("pedido", "passo")]
    assert sorted(trilha.resumo) == esperado
    assert str(execucao.falha) == "classificacao:RuntimeError"


def test_passo_que_para_encerra_sem_rodar_os_outros_nem_mudar_o_resumo():
    barrada, fixo = SaidaGuarda(barrada=True, motivo="rajada"), {"motivo": "rajada"}
    resultado, _, trilha = rodar(
        etapa(
            saida=barrada,
            para=lambda s: s.barrada,
            resumo=lambda _: (TipoEvento.BARRADA_FLOOD, fixo),
        ),
        etapa(Passo.RISCO),
    )

    assert resultado.content == barrada
    assert trilha.resumo == [("guarda", "barrada_flood")]
    assert (trilha[0].completo()["motivo"], trilha[0].completo()["fila"]) == ("rajada", 5)
    assert fixo == {"motivo": "rajada"}


@pytest.mark.parametrize(
    ("campo", "funcao", "erro"),
    [
        ("resumo", lambda _: {}[TEXTO], "KeyError"),
        ("para", lambda _: {}[TEXTO], "KeyError"),
        ("resumo", lambda _: (TipoEvento.PASSO, None), "TypeError"),
        ("resumo", lambda _: ("inventado", {}), "ValueError"),
    ],
)
def test_resumo_ou_parada_que_quebra_falha_o_passo(campo, funcao, erro):
    trilha = Trilha()
    with pytest.raises(FalhaDoPasso, match=f"^guarda:{erro}$"):
        rodar(etapa(**{campo: funcao}), trilha=trilha)

    assert trilha.resumo == [("guarda", "falhou")]


def test_evento_que_falha_nao_derruba_o_passo(caplog):
    class Quebrada(Trilha):
        async def anotar(self, medicao):
            raise RuntimeError(TEXTO)

    resultado, _, _ = rodar(etapa(), trilha=Quebrada())

    assert resultado.content == PASSOU
    assert "Passo guarda sem evento (RuntimeError)" in caplog.text
    assert TEXTO not in caplog.text


@pytest.mark.parametrize("ultima", [False, True])
@pytest.mark.parametrize("saida", [ValueError(TEXTO), FalhaDoPasso(Passo.OFERTA, "SemSaida")])
def test_falha_da_ultima_tentativa_e_grave(saida, ultima):
    trilha = Trilha()
    execucao = Execucao("v3.4", trilha.anotar, ultima)
    fluxo = Workflow(steps=[execucao.montar(etapa(saida=saida))], db=None, telemetry=False)
    with pytest.raises(FalhaDoPasso) as falha:
        asyncio.run(fluxo.arun(entrada()))

    assert (falha.value.grave, trilha[0].completo()["grave"]) == (ultima, ultima)


def em_paralelo(execucao, etapas):
    return [Parallel(*map(execucao.montar, etapas))]


def em_serie(execucao, etapas):
    return [execucao.montar(etapas[0])]


@pytest.mark.parametrize("reacao", [asyncio.CancelledError, ValueError, None])
@pytest.mark.parametrize("arranjo", [em_serie, em_paralelo])
def test_passo_cancelado_de_fora_guarda_so_o_custo(arranjo, reacao):
    async def prender(_, medicao):
        medicao.somar_ia(0.01, "typesafe/jev")
        medicao.somar_ia(None, "typesafe/jev")
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(5)
        if reacao:
            raise reacao
        return PASSOU

    async def prender_sem_ia(*_):
        await asyncio.sleep(5)

    async def rodar_no_prazo():
        fluxo = Workflow(steps=arranjo(execucao, etapas), db=None, telemetry=False)
        async with asyncio.timeout(0.3):
            await fluxo.arun(entrada())

    trilha = Trilha()
    execucao = Execucao("v3.4", trilha.anotar)
    etapas = [etapa(executar=prender), etapa(Passo.PEDIDO, executar=prender_sem_ia)]
    with pytest.raises(TimeoutError):
        asyncio.run(rodar_no_prazo())

    assert trilha.resumo == [("guarda", "passo")]
    dados = {"passo": "guarda", "contato": 12, "fila": 5, "tentativa": 1, "canal": "email"}
    gasto = {"custoUsd": 0.01, "chamadasIa": 2, "semCusto": 1, "modelo": "typesafe/jev"}
    assert trilha[0].completo() == dados | gasto | {"interrompido": True}
    assert (trilha[0].duracao_ms, execucao.falha) == (None, None)


def test_cancelamento_no_meio_do_evento_da_falha_espera_e_guarda_o_grave():
    class Lenta(Trilha):
        async def anotar(self, medicao):
            await asyncio.sleep(0.6)
            return await super().anotar(medicao)

    async def rodar_no_prazo():
        passos = [execucao.montar(etapa(saida=ValueError(TEXTO)))]
        async with asyncio.timeout(0.3):
            await Workflow(steps=passos, db=None, telemetry=False).arun(entrada())

    trilha = Lenta()
    execucao = Execucao("v3.4", trilha.anotar, ultima=True)
    with pytest.raises(TimeoutError):
        asyncio.run(rodar_no_prazo())

    assert (trilha.resumo, execucao.falha.grave) == ([("guarda", "falhou")], True)


@pytest.mark.parametrize("arranjo", [em_serie, em_paralelo])
def test_porta_que_se_cancela_sozinha_e_falha_do_passo(arranjo):
    trilha = Trilha()
    execucao = Execucao("v3.4", trilha.anotar)
    passos = arranjo(execucao, [etapa(saida=asyncio.CancelledError()), etapa(Passo.PEDIDO)])
    with contextlib.suppress(FalhaDoPasso):
        asyncio.run(Workflow(steps=passos, db=None, telemetry=False).arun(entrada()))

    assert str(execucao.falha) == "guarda:CancelledError"
    assert ("guarda", "falhou") in trilha.resumo


def test_entrada_que_nao_e_a_do_fluxo_e_recusada():
    with pytest.raises(FalhaDoPasso, match="^entrada:EntradaInvalida$"):
        rodar(etapa(), conversa=PASSOU)
