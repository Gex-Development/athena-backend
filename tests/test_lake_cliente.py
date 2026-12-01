import io
import json
import logging
import traceback

import pytest
from botocore.awsrequest import AWSResponse
from botocore.exceptions import EndpointConnectionError, ParamValidationError, ReadTimeoutError

from athena.config.settings import Settings
from athena.lake import executor
from athena.lake.executor import ExecutorAthena, FalhaLake, cliente_athena, criar_executor
from tests.athena_falso import TEXTO, AthenaFalso, erro_aws, execucao, pagina

SQL = "SELECT a FROM fct_transacoes WHERE id_cliente = ?"


def configuracao(**valores):
    base = {"database_url": "postgresql://u:s@h/db", "workgroup": "g", "output": "s3://exemplo/"}
    chaves = {"aws_region": "sa-east-1", "aws_access_key_id": "x", "aws_secret_access_key": "y"}
    return Settings(**base | chaves | valores)


def rodar(cliente):
    return ExecutorAthena(cliente, "grupo", 1000).executar(SQL, [TEXTO])


def cliente_que_recebe(*respostas, pedidos=None):
    cliente, fila = cliente_athena(configuracao()), list(respostas)

    def responder(request, **_):
        if pedidos is not None:
            pedidos.append(request.headers["X-Amz-Target"])
        status, corpo = fila.pop(0)
        bruto = io.BytesIO()
        bruto.stream = lambda **_: iter([json.dumps(corpo).encode()])
        return AWSResponse(request.url, status, {}, bruto)

    cliente.meta.events.register("before-send.athena.*", responder)
    return cliente


@pytest.mark.parametrize(
    ("erro", "nome"),
    [
        (erro_aws("TooManyRequestsException"), "TooManyRequestsException"),
        (erro_aws("AccessDeniedException"), "AccessDeniedException"),
        (erro_aws(TEXTO), "ClientError"),
        (ReadTimeoutError(endpoint_url="https://exemplo.com"), "ReadTimeoutError"),
        (EndpointConnectionError(endpoint_url="https://exemplo.com"), "EndpointConnectionError"),
        (ParamValidationError(report=TEXTO), "ParamValidationError"),
        (KeyError(TEXTO), "KeyError"),
    ],
)
def test_erro_da_aws_vira_falha_so_com_o_nome(erro, nome, caplog):
    with caplog.at_level(logging.DEBUG), pytest.raises(FalhaLake, match=nome) as falha:
        rodar(AthenaFalso(paginas=[erro]))

    assert nome in caplog.text
    assert TEXTO not in "".join(traceback.format_exception(falha.value)) + caplog.text


def test_erro_no_meio_da_espera_cancela_a_consulta():
    falso = AthenaFalso(erro_aws("InternalServerException", 500))

    with pytest.raises(FalhaLake, match="InternalServerException"):
        rodar(falso)
    assert falso.parou == ["1"]


@pytest.mark.parametrize("corpo", [{}, [], "<html>", {"QueryExecutionId": "1"}])
def test_resposta_fora_do_formato_vira_falha(corpo):
    with pytest.raises(FalhaLake):
        rodar(cliente_que_recebe((200, corpo), (200, {}), (200, {})))


def test_pagina_de_resultados_fora_do_formato_vira_falha():
    pronta = {"QueryExecution": execucao("SUCCEEDED")}
    respostas = [(200, {"QueryExecutionId": "1"}), (200, pronta), (200, {"ResultSet": []})]
    pedidos = []

    with pytest.raises(FalhaLake, match="TypeError|AttributeError|KeyError"):
        rodar(cliente_que_recebe(*respostas, pedidos=pedidos))
    assert pedidos[-1] == b"AmazonAthena.GetQueryResults"


@pytest.mark.parametrize("status", [500, 503])
def test_consulta_que_falha_nao_e_enviada_de_novo(status):
    pedidos = []

    with pytest.raises(FalhaLake):
        rodar(cliente_que_recebe(*[(status, {})] * 5, pedidos=pedidos))
    assert pedidos == [b"AmazonAthena.StartQueryExecution"]


def test_cliente_real_nao_poe_sql_parametro_nem_texto_da_aws_no_log(caplog):
    cliente = cliente_que_recebe((400, {"__type": "InvalidRequestException", "message": TEXTO}))

    with caplog.at_level(logging.DEBUG), pytest.raises(FalhaLake) as falha:
        rodar(cliente)
    registro = "".join(traceback.format_exception(falha.value)) + caplog.text
    assert "InvalidRequestException" in registro
    assert TEXTO not in registro


def test_registro_traz_so_o_motivo_da_falha(caplog):
    with caplog.at_level(logging.DEBUG):
        resultado = rodar(AthenaFalso(paginas=[pagina(("a", "b"), (TEXTO, "x"))]))
        assert caplog.text == ""
        with pytest.raises(FalhaLake):
            rodar(AthenaFalso(execucao("FAILED", status={"StateChangeReason": TEXTO})))

    assert "não concluiu" in caplog.text
    assert TEXTO not in caplog.text and TEXTO not in repr(resultado)


@pytest.mark.parametrize("campo", ["aws_access_key_id", "aws_secret_access_key", "workgroup"])
def test_sem_credencial_ou_workgroup_nao_ha_executor(campo):
    assert criar_executor(configuracao(**{campo: None})) is None


def test_cliente_que_nao_pode_ser_criado_nao_derruba_o_servico(caplog):
    assert criar_executor(configuracao(aws_region="regiao invalida")) is None
    assert "InvalidRegionError" in caplog.text


def test_com_credencial_usa_as_configuracoes(monkeypatch):
    criados = []
    monkeypatch.setattr(executor.boto3, "client", lambda *a, **opcoes: criados.append(opcoes))

    lake = criar_executor(configuracao(lake_teto_bytes=10**8))

    assert (lake.workgroup, lake.teto_bytes, lake.saida) == ("g", 10**8, "s3://exemplo/")
    [opcoes] = criados
    chaves = {"region_name": "sa-east-1", "aws_access_key_id": "x", "aws_secret_access_key": "y"}
    assert opcoes.items() >= chaves.items()
    rede = opcoes["config"]
    assert (rede.connect_timeout, rede.read_timeout) == (2, 5)
    assert rede.retries == {"mode": "standard", "total_max_attempts": 1}
