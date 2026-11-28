import sys
import time
from collections.abc import Callable
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from athena.config.settings import Settings, get_settings

URL_DECISOES = "https://openrouter.ai/api/alpha/decisions"
MODELO_JEV = "typesafe/jev-1.13"
PROVEDOR_ZDR = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
PERGUNTA = {"type": "noul", "instructions": "Test?", "criteria": {"true": "yes", "false": "no"}}
ESPERA_LAKE = 30


class Pendente(Exception):
    pass


class Reprovado(Exception):
    pass


def testar_postgres(settings: Settings) -> str:
    motor = create_engine(settings.database_url, connect_args={"connect_timeout": 10})
    try:
        with motor.connect() as conexao:
            vetor = conexao.execute(
                text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one()
    finally:
        motor.dispose()
    if not vetor:
        raise Reprovado("PgVector não está instalado no banco")
    return "conectado, PgVector instalado"


def testar_chatwoot(settings: Settings, cliente: httpx.Client | None = None) -> str:
    if not all((settings.chatwoot_api_token, settings.chatwoot_api_url, settings.chatwoot_conta)):
        raise Pendente("falta o token, a URL ou a conta do Chatwoot")
    url = f"{settings.chatwoot_api_url.rstrip('/')}/api/v1/profile"
    resposta = (cliente or httpx).get(
        url, headers={"api_access_token": settings.chatwoot_api_token}, timeout=20
    )
    resposta.raise_for_status()
    papeis = [
        conta.get("role")
        for conta in resposta.json().get("accounts", [])
        if conta.get("id") == settings.chatwoot_conta
    ]
    if not papeis:
        raise Reprovado(f"o usuário do token não está na conta {settings.chatwoot_conta}")
    if papeis[0] != "agent":
        raise Reprovado("o usuário do token precisa ter papel de agente")
    return f"token válido na conta {settings.chatwoot_conta}, papel de agente"


def testar_openrouter(settings: Settings, cliente: httpx.Client | None = None) -> str:
    if not settings.openrouter_api_key:
        raise Pendente("falta ATHENA_OPENROUTER_API_KEY")
    resposta = (cliente or httpx).post(
        URL_DECISOES,
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
        json={
            "model": MODELO_JEV,
            "provider": PROVEDOR_ZDR,
            "state": "Health check.",
            "questions": {"saude": PERGUNTA},
        },
        timeout=60,
    )
    resposta.raise_for_status()
    if "saude" not in resposta.json().get("answers", {}):
        raise Reprovado("resposta sem a pergunta enviada")
    return "Jev respondeu com ZDR exigido na requisição"


def testar_lake(settings: Settings, athena: Any = None) -> str:
    if not all((settings.aws_access_key_id, settings.aws_secret_access_key, settings.workgroup)):
        raise Pendente("falta a credencial da AWS ou ATHENA_WORKGROUP")
    athena = athena or boto3.client(
        "athena",
        region_name=settings.aws_region,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        config=Config(connect_timeout=10, read_timeout=20, retries={"max_attempts": 2}),
    )
    saida = {"ResultConfiguration": {"OutputLocation": settings.output}} if settings.output else {}
    consulta = athena.start_query_execution(
        QueryString="SELECT 1", WorkGroup=settings.workgroup, **saida
    )["QueryExecutionId"]
    limite = time.monotonic() + ESPERA_LAKE
    while time.monotonic() < limite:
        execucao = athena.get_query_execution(QueryExecutionId=consulta)["QueryExecution"]
        estado = execucao["Status"]["State"]
        if estado == "SUCCEEDED":
            return f"consulta de teste concluída no workgroup {settings.workgroup}"
        if estado in {"FAILED", "CANCELLED"}:
            raise Reprovado(f"consulta de teste terminou como {estado}")
        time.sleep(1)
    raise Reprovado(f"consulta de teste passou de {ESPERA_LAKE} s")


TESTES: dict[str, Callable[[Settings], str]] = {
    "postgres": testar_postgres,
    "chatwoot": testar_chatwoot,
    "lake": testar_lake,
    "openrouter": testar_openrouter,
}


def explicar(falha: Exception) -> str:
    if isinstance(falha, (Pendente, Reprovado)):
        return str(falha)
    if isinstance(falha, httpx.HTTPStatusError):
        return f"HTTP {falha.response.status_code}"
    if isinstance(falha, ClientError):
        return str(falha.response.get("Error", {}).get("Code", "ClientError"))
    return type(falha).__name__


def rodar(settings: Settings) -> bool:
    tudo_certo = True
    for nome, testar in TESTES.items():
        try:
            estado, detalhe = "ok", testar(settings)
        except Exception as falha:
            estado = "PENDENTE" if isinstance(falha, Pendente) else "FALHOU"
            detalhe, tudo_certo = explicar(falha), False
        print(f"{nome:<11} {estado:<9} {detalhe}")
    return tudo_certo


def principal() -> int:
    try:
        settings = get_settings()
    except ValidationError as falha:
        for erro in falha.errors(include_input=False, include_url=False):
            print(f"{'config':<11} {'PENDENTE':<9} {erro['msg']}")
        return 1
    return 0 if rodar(settings) else 1


if __name__ == "__main__":
    sys.exit(principal())
