import os

import pytest
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from athena.config.settings import Settings

os.environ.setdefault("ATHENA_DATABASE_URL", "postgresql://teste:teste@localhost:5432/teste")
os.environ.setdefault("ATHENA_AMBIENTE", "local")
FORA_DOS_TESTES = """
AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_PROFILE AWS_DEFAULT_PROFILE
ATHENA_WORKGROUP ATHENA_OUTPUT ATHENA_OPENROUTER_API_KEY
"""
for nome in FORA_DOS_TESTES.split():
    os.environ.pop(nome, None)
Settings.model_config["env_file"] = None
if url_do_env := dotenv_values(".env").get("ATHENA_TEST_DATABASE_URL"):
    os.environ.setdefault("ATHENA_TEST_DATABASE_URL", url_do_env)


def banco_descartavel(url: str) -> bool:
    return (make_url(url).database or "").endswith(("_teste", "_test"))


def pytest_configure() -> None:
    url = os.environ.get("ATHENA_TEST_DATABASE_URL")
    if url and not banco_descartavel(url):
        raise pytest.UsageError(
            "ATHENA_TEST_DATABASE_URL precisa apontar para um banco descartável, "
            "com nome terminado em _teste ou _test. Os testes apagam e recriam tabelas."
        )
