import logging
import os
from decimal import Decimal

import pytest

from athena.agentes.ligacoes import fontes_do_lake, ligar
from athena.agentes.pedido import Buscador, Fontes
from athena.config.settings import Settings
from athena.identificacao.chaves import hash_do_email
from athena.lake import executor
from tests.athena_falso import AthenaFalso, erro_aws, execucao
from tests.fluxo_falso import entrada
from tests.jev_falso import JevFalso
from tests.lake_linhas import EVENTO, LakeComLinhas, linha
from tests.test_buscador_do_fluxo import modelo_que_le, nova_medicao
from tests.test_lake_rastreios_reais import ENVIO
from tests.test_worker_processo import CHATWOOT, config

CREDENCIAL = {"aws_access_key_id": "x", "aws_secret_access_key": "y", "workgroup": "g"}
NADA_LIDO = {"order_ids": [], "emails": [], "phones": []}
DELA = {"id_cliente": hash_do_email("ana@exemplo.com"), "id_transacao_gateway": "AAAA1111"}


class AthenaPeloSql(AthenaFalso):
    def __init__(self, *linhas, falha=None):
        super().__init__()
        self.linhas, self.falha = linhas, falha

    def start_query_execution(self, **pedido):
        super().start_query_execution(**pedido)
        return {"QueryExecutionId": "envio" if "fct_fulfillment" in pedido["QueryString"] else "1"}

    def get_query_execution(self, **_):
        if self.falha:
            raise self.falha
        return {"QueryExecution": execucao()}

    def get_query_results(self, QueryExecutionId, **_):
        linhas = [ENVIO] if QueryExecutionId == "envio" else self.linhas
        return LakeComLinhas(*linhas).falso.paginas[0]


def fontes(monkeypatch, falso):
    monkeypatch.setattr(executor.boto3, "client", lambda *_, **__: falso)
    return fontes_do_lake(config(**CREDENCIAL))


def buscar(lidas):
    buscador = Buscador(lidas, JevFalso().sensor(), "chave", modelo_que_le(NADA_LIDO))
    return buscador(entrada(), nova_medicao())


@pytest.mark.parametrize("campo", [*CREDENCIAL])
def test_sem_credencial_ou_workgroup_as_fontes_ficam_vazias(campo):
    assert fontes_do_lake(config(**CREDENCIAL | {campo: None})) == Fontes()


def test_os_testes_nao_enxergam_a_credencial_da_maquina(monkeypatch, tmp_path):
    chaves = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "ATHENA_WORKGROUP", "ATHENA_OUTPUT")
    (tmp_path / ".env").write_text("\n".join(f"{nome}=x" for nome in chaves), encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    settings = Settings()

    assert fontes_do_lake(settings) == Fontes()
    assert (settings.aws_access_key_id, settings.workgroup, settings.output) == (None, None, None)
    assert not {*chaves, "AWS_PROFILE", "AWS_DEFAULT_PROFILE"} & set(os.environ)


@pytest.mark.parametrize(("campos", "avisa"), [({}, True), (CREDENCIAL, False)])
def test_as_portas_usam_o_lake_so_quando_ha_credencial(monkeypatch, caplog, campos, avisa):
    criados = []
    monkeypatch.setattr(executor.boto3, "client", lambda *_, **__: criados.append(1))

    assert ligar(config(openrouter_api_key="chave-inventada", **CHATWOOT, **campos), None)

    assert ("Lake sem ligação" in caplog.text) is avisa
    assert len(criados) == (0 if avisa else 1)


def test_busca_do_fluxo_com_as_fontes_do_lake(monkeypatch, caplog):
    falso = AthenaPeloSql(linha(DELA, EVENTO))
    with caplog.at_level(logging.DEBUG):
        saida = buscar(fontes(monkeypatch, falso))

    assert (saida.situacao, [p.codigo for p in saida.pedidos]) == ("encontrado", ["AAAA1111"])
    assert saida.pedidos[0].permite_automatico
    ficha = saida.ficha
    assert (ficha.valor_sem_taxas_usd, ficha.estornado_usd) == (Decimal(90), Decimal(22))
    assert [r.codigo_rastreio for r in saida.rastreios] == ["RASTREIO1"]
    assert saida.resumo["orders"][0]["charged_usd"] == 110.0
    segredos = ("ana@exemplo.com", DELA["id_cliente"], "AAAA1111", "RASTREIO1")
    assert not any(texto in caplog.text for texto in segredos)
    assert not any("ana@exemplo.com" in str(pedido) for pedido in falso.pedidos)


def test_lake_vazio_e_lake_fora_nao_se_confundem(monkeypatch):
    falha = erro_aws("ThrottlingException")
    vazio = buscar(fontes(monkeypatch, AthenaPeloSql()))
    fora = buscar(fontes(monkeypatch, AthenaPeloSql(falha=falha)))

    assert (vazio.situacao, fora.situacao) == ("sem_chave", "indisponivel")
