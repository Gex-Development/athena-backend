import json

import httpx
import pytest
from botocore.exceptions import ClientError
from sqlalchemy.exc import OperationalError

from athena import saude
from athena.config.settings import Settings
from athena.ia.openrouter import ErroEstadoGrande, ErroModelo

SEGREDO = "valor-muito-secreto"


def configuracao(**valores) -> Settings:
    base = {
        "database_url": f"postgresql://u:{SEGREDO}@127.0.0.1:1/nada",
        "chatwoot_api_url": "https://chat.exemplo.com/",
        "chatwoot_conta": 1,
        "chatwoot_api_token": SEGREDO,
        "openrouter_api_key": SEGREDO,
        "workgroup": "grupo",
        "aws_access_key_id": SEGREDO,
        "aws_secret_access_key": SEGREDO,
        "output": None,
    }
    return Settings(**base | valores)


def cliente(status: int, corpo: dict, pedidos: list | None = None) -> httpx.Client:
    def responder(pedido: httpx.Request) -> httpx.Response:
        (pedidos if pedidos is not None else []).append(pedido)
        return httpx.Response(status, json=corpo, request=pedido)

    return httpx.Client(transport=httpx.MockTransport(responder))


class LakeFalso:
    def __init__(self, *estados):
        self.estados = list(estados)
        self.pedido = None

    def start_query_execution(self, **pedido):
        self.pedido = pedido
        return {"QueryExecutionId": "1"}

    def get_query_execution(self, **_):
        return {"QueryExecution": {"Status": {"State": self.estados.pop(0)}}}


def test_postgres_fora_do_ar_nao_mostra_a_senha():
    with pytest.raises(OperationalError) as falha:
        saude.testar_postgres(configuracao())

    assert saude.explicar(falha.value) == "OperationalError"


def test_chatwoot_exige_papel_de_agente_na_conta():
    pedidos = []
    conta = {"accounts": [{"id": 1, "role": "agent"}]}

    assert "papel de agente" in saude.testar_chatwoot(configuracao(), cliente(200, conta, pedidos))
    assert str(pedidos[0].url) == "https://chat.exemplo.com/api/v1/profile"
    assert pedidos[0].headers["api_access_token"] == SEGREDO
    with pytest.raises(saude.Reprovado, match="papel de agente"):
        saude.testar_chatwoot(
            configuracao(), cliente(200, {"accounts": [{"id": 1, "role": "administrator"}]})
        )
    with pytest.raises(saude.Reprovado, match="não está na conta 1"):
        saude.testar_chatwoot(configuracao(), cliente(200, {"accounts": [{"id": 2}]}))


def test_openrouter_exige_zdr_na_requisicao():
    pedidos = []
    resposta = {"answers": {"saude": {"type": "noul", "noul": 0.9}}}

    saude.testar_openrouter(configuracao(), cliente(200, resposta, pedidos))

    enviado = json.loads(pedidos[0].content)
    provedor = enviado["provider"]
    assert enviado["state"]["conversation"][0]["text"] == "Health check."
    assert provedor["zdr"] is True
    assert provedor["allow_fallbacks"] is False
    with pytest.raises(saude.Reprovado, match="sem a pergunta"):
        saude.testar_openrouter(configuracao(), cliente(200, {"answers": {}}))
    tentados = []
    with pytest.raises(ErroEstadoGrande):
        grande = cliente(400, {"error": "max_tokens_exceeded"}, tentados)
        saude.testar_openrouter(configuracao(), grande)
    assert len(tentados) == 1
    with pytest.raises(ErroModelo) as falha:
        saude.testar_openrouter(configuracao(), cliente(401, {"error": SEGREDO}))
    assert saude.explicar(falha.value) == "HTTP 401"


def test_lake_espera_a_consulta_e_reprova_falha(monkeypatch):
    monkeypatch.setattr(saude.time, "sleep", lambda _: None)
    lake = LakeFalso("RUNNING", "SUCCEEDED")

    assert "grupo" in saude.testar_lake(configuracao(), lake)
    assert lake.pedido == {"QueryString": "SELECT 1", "WorkGroup": "grupo"}
    com_saida = LakeFalso("SUCCEEDED")
    saude.testar_lake(configuracao(output="s3://saida/"), com_saida)
    assert com_saida.pedido["ResultConfiguration"] == {"OutputLocation": "s3://saida/"}
    with pytest.raises(saude.Reprovado, match="FAILED"):
        saude.testar_lake(configuracao(), LakeFalso("FAILED"))
    relogio = iter([0, 1, saude.ESPERA_LAKE + 1])
    monkeypatch.setattr(saude.time, "monotonic", lambda: next(relogio))
    with pytest.raises(saude.Reprovado, match="passou de 30 s"):
        saude.testar_lake(configuracao(), LakeFalso("RUNNING"))


@pytest.mark.parametrize(
    ("testar", "faltando"),
    [
        (saude.testar_chatwoot, {"chatwoot_api_token": None}),
        (saude.testar_chatwoot, {"chatwoot_conta": None}),
        (saude.testar_openrouter, {"openrouter_api_key": None}),
        (saude.testar_lake, {"workgroup": None}),
    ],
)
def test_sem_chave_fica_pendente(testar, faltando):
    with pytest.raises(saude.Pendente):
        testar(configuracao(**faltando))


def test_configuracao_incompleta_nao_derruba_o_comando(monkeypatch, capsys):
    def incompleta():
        return Settings(ambiente="producao", papel="worker", database_url=f"postgres://{SEGREDO}")

    for nome in ("OPENROUTER_API_KEY", "PLANILHAS_CLIENT_SECRET"):
        monkeypatch.delenv(f"ATHENA_{nome}", raising=False)
    monkeypatch.setattr(saude, "get_settings", incompleta)

    assert saude.principal() == 1
    saida = capsys.readouterr().out
    assert "PENDENTE" in saida
    assert "ATHENA_OPENROUTER_API_KEY" in saida
    assert SEGREDO not in saida


def test_relatorio_nao_mostra_segredo_e_so_passa_com_tudo_ok(monkeypatch, capsys):
    erro_http = httpx.HTTPStatusError(
        SEGREDO, request=httpx.Request("GET", "https://x"), response=httpx.Response(401)
    )
    erro_aws = ClientError({"Error": {"Code": "AccessDenied", "Message": SEGREDO}}, "Consulta")

    def lancar(falha):
        def testar(_):
            raise falha

        return testar

    falhas = {"a": erro_http, "b": erro_aws, "c": ValueError(SEGREDO), "d": saude.Pendente("falta")}
    monkeypatch.setattr(saude, "TESTES", {n: lancar(f) for n, f in falhas.items()})
    assert saude.rodar(configuracao()) is False
    saida = capsys.readouterr().out
    assert SEGREDO not in saida
    assert all(t in saida for t in ("HTTP 401", "AccessDenied", "ValueError", "PENDENTE"))
    monkeypatch.setattr(saude, "TESTES", {"a": lambda _: "certo"})
    assert saude.rodar(configuracao()) is True
