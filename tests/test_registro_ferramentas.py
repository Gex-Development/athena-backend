import json
import logging
import math
import subprocess
import sys
from unittest.mock import Mock

import pytest
from agno.agent import Agent
from agno.agent._tools import parse_tools
from agno.models.openrouter import OpenRouter
from agno.run import RunContext
from agno.tools.function import FunctionCall
from agno.utils import log
from agno.utils.functions import get_function_call
from pydantic import BaseModel

from athena.config.logs import LOGGERS_DO_AGNO, sem_argumentos
from athena.ferramentas.registro import FALHA, ErroEntrada, Ferramenta, funcao_do_agno, rodar
from athena.main import criar_agent_os

CLIENTE = "ana.inventada@exemplo.com"
ESQUEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"email": {"type": "string"}, "nome": {"type": "string"}},
    "required": ["email"],
}


@pytest.fixture
def log_do_agno(monkeypatch):
    linhas = []
    coletor = logging.Handler()
    coletor.emit = lambda registro: linhas.append(coletor.format(registro))
    monkeypatch.setattr(log, "log_tracebacks", True)
    for logger in LOGGERS_DO_AGNO:
        monkeypatch.setattr(logger, "handlers", [coletor])
        monkeypatch.setattr(logger, "filters", [])
        logger.setLevel(logging.DEBUG)
    yield linhas
    for logger in LOGGERS_DO_AGNO:
        logger.setLevel(logging.INFO)


def ferramenta(executar=dict, **opcoes):
    return Ferramenta("buscar", "Busca um cliente.", ESQUEMA["properties"], executar, **opcoes)


def chamar(executar, dados):
    return FunctionCall(function=funcao_do_agno(ferramenta(executar)), arguments=dados).execute()


@pytest.mark.parametrize("saida_estruturada", [None, BaseModel])
def test_esquema_chega_ao_modelo_como_declarado(saida_estruturada):
    funcao = funcao_do_agno(ferramenta(obrigatorias=("email",)))
    contexto = RunContext(run_id="1", session_id="1", output_schema=saida_estruturada)

    [pronta] = parse_tools(Agent(), [funcao], OpenRouter(), contexto)

    assert (pronta.name, pronta.description) == ("buscar", "Busca um cliente.")
    assert pronta.to_dict()["parameters"] == ESQUEMA
    assert (pronta.strict, pronta.has_side_effects, pronta.cache_results) == (False, False, False)


@pytest.mark.parametrize(
    "campos",
    [{"nome": nome} for nome in ("", "não", "buscar cliente", "a" * 65)]
    + [{"limite": 0}, {"obrigatorias": ("inventada",)}],
)
def test_ferramenta_mal_declarada_e_recusada(campos):
    base = {"nome": "a" * 64, "descricao": "d", "propriedades": {}, "executar": dict}

    assert Ferramenta(**base).limite == 16_000
    with pytest.raises(ValueError):
        Ferramenta(**base | campos)


def test_devolve_json_compacto_com_acento():
    saida = chamar(lambda argumentos: {"visto": argumentos["email"], "nota": "não"}, {"email": "x"})

    assert (saida.status, saida.result) == ("success", '{"visto":"x","nota":"não"}')


@pytest.mark.parametrize("dados", [{"email": CLIENTE, "agent": 1}, {"inventado": CLIENTE}])
def test_argumento_desconhecido_chega_a_ferramenta_e_nao_vai_ao_log(dados, log_do_agno, caplog):
    saida = chamar(lambda recebidos: {"total": len(recebidos)}, dados)

    assert json.loads(saida.result) == {"total": len(dados)}
    assert CLIENTE not in "".join(log_do_agno) + caplog.text


def test_erro_de_entrada_explica_e_qualquer_outro_vira_frase_fixa(log_do_agno, caplog):
    entrada = chamar(Mock(side_effect=ErroEntrada("E-mail inválido.")), {"email": CLIENTE})
    outro = chamar(Mock(side_effect=RuntimeError(CLIENTE)), {"email": CLIENTE})

    assert json.loads(entrada.result) == {"erro": "E-mail inválido."}
    assert json.loads(outro.result) == {"erro": FALHA}
    assert "buscar falhou: RuntimeError" in caplog.text
    assert CLIENTE not in outro.result + caplog.text + "".join(log_do_agno)


@pytest.mark.parametrize("ruim", [None, 3, "", [], [{1: 1, 2: 2}], {1: object()}, {"n": math.nan}])
def test_saida_que_nao_vira_json_vira_frase_fixa(ruim):
    assert json.loads(chamar(lambda _: ruim, {}).result) == {"erro": FALHA}


def test_meio_emoji_nao_quebra_o_envio_ao_modelo():
    assert chamar(lambda _: {"t": "oi \ud83d"}, {}).result == '{"t":"oi ?"}'


def test_saida_grande_e_cortada_com_aviso():
    grande = ferramenta(lambda _: {"t": "a" * 50}, limite=20)
    justa = ferramenta(lambda _: {"t": "a" * 12}, limite=20)
    erro = ferramenta(Mock(side_effect=ErroEntrada("a" * 50)), limite=20)

    assert rodar(grande, {}) == '{"t":"' + "a" * 14 + "… [resultado cortado]"
    assert rodar(erro, {}) == '{"erro":"' + "a" * 11 + "… [resultado cortado]"
    assert rodar(justa, {}) == '{"t":"' + "a" * 12 + '"}'


@pytest.mark.parametrize(
    ("nome", "cru"),
    [
        ("buscar", f'{{"email": "{CLIENTE}"'),
        ("buscar", f'["{CLIENTE}"]'),
        (f"buscar\n{CLIENTE}", "{}"),
    ],
)
def test_chamada_malformada_nao_vai_ao_log_do_agno(nome, cru, log_do_agno):
    chamada = get_function_call(nome, cru, functions={"buscar": funcao_do_agno(ferramenta())})

    assert chamada is None or chamada.error
    assert log_do_agno == ["Agno: chamada de ferramenta recusada"]


def test_chamada_que_o_agno_nao_consegue_rodar_nao_vai_ao_log(log_do_agno):
    funcoes = {"buscar": funcao_do_agno(ferramenta())}
    chamada = get_function_call("buscar", f'{{1: "{CLIENTE}"}}', functions=funcoes)

    assert chamada.execute().status == "failure"
    assert log_do_agno == ["Agno: chamada de ferramenta recusada", "Agno: TypeError"]


def test_detalhe_do_agno_some_e_o_resto_do_log_continua(log_do_agno):
    funcao_do_agno(ferramenta())

    for logger in LOGGERS_DO_AGNO:
        logger.debug(CLIENTE)
        logger.warning("banco %s", "fora")

    assert log_do_agno == ["banco fora"] * 3


@pytest.mark.parametrize("ligar", [criar_agent_os, lambda: funcao_do_agno(ferramenta())])
def test_subir_a_api_ou_registrar_ferramenta_liga_a_protecao_uma_vez(ligar, log_do_agno):
    redes = [*map(logging.getLogger, ("httpx", "httpcore", "httpx2", "httpcore2", "openai"))]
    for rede in redes:
        rede.setLevel(logging.DEBUG)

    ligar()
    ligar()

    assert [logger.filters for logger in LOGGERS_DO_AGNO] == [[sem_argumentos]] * 3
    assert not any(rede.isEnabledFor(logging.INFO) for rede in redes)


def test_openai_log_no_ambiente_nao_desfaz_a_protecao(monkeypatch):
    monkeypatch.setenv("OPENAI_LOG", "debug")
    passos = "import athena.main, openai, logging; print(logging.getLogger('openai').level)"

    assert subprocess.check_output([sys.executable, "-c", passos]).split() == [b"30"]
