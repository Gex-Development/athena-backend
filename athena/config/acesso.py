import logging

LOGS_COM_URL = ("uvicorn.access", "uvicorn.error")


def sem_parametros(registro: logging.LogRecord) -> bool:
    if isinstance(registro.args, tuple):
        registro.args = tuple(
            parte.partition("?")[0] if isinstance(parte, str) else parte for parte in registro.args
        )
    return True


def proteger_log_de_acesso() -> None:
    for nome in LOGS_COM_URL:
        logging.getLogger(nome).addFilter(sem_parametros)
