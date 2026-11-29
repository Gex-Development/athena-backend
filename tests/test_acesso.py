import logging

import pytest

from athena.config.acesso import LOGS_COM_URL, proteger_log_de_acesso
from athena.main import configurar_logs

HTTP = '%s - "%s %s HTTP/%s" %d'
CHAMADA = "/v1/integracoes/planilhas/callback"


@pytest.fixture(autouse=True)
def sem_filtros(monkeypatch):
    for nome in LOGS_COM_URL:
        monkeypatch.setattr(logging.getLogger(nome), "filters", [])


def test_log_de_acesso_nao_guarda_os_parametros_da_url(caplog):
    configurar_logs("INFO")
    acesso = logging.getLogger("uvicorn.access")

    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        for caminho in (f"{CHAMADA}?code=x&state=y", f"{CHAMADA}?a=1?code=x", "/health"):
            acesso.info(HTTP, "127.0.0.1:1", "GET", caminho, "1.1", 302)
        acesso.info("sem argumentos")

    assert caplog.messages == [
        f'127.0.0.1:1 - "GET {CHAMADA} HTTP/1.1" 302',
        f'127.0.0.1:1 - "GET {CHAMADA} HTTP/1.1" 302',
        '127.0.0.1:1 - "GET /health HTTP/1.1" 302',
        "sem argumentos",
    ]


def test_log_de_websocket_tambem_perde_os_parametros(caplog):
    configurar_logs("INFO")

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        logging.getLogger("uvicorn.error").info(
            '%s - "WebSocket %s" %d', "127.0.0.1:1", "/workflows/ws?token=x", 403
        )

    assert caplog.messages == ['127.0.0.1:1 - "WebSocket /workflows/ws" 403']


def test_proteger_duas_vezes_nao_repete_o_filtro():
    proteger_log_de_acesso()
    proteger_log_de_acesso()

    assert [len(logging.getLogger(nome).filters) for nome in LOGS_COM_URL] == [1, 1]
