import logging
import re

import openai
from agno.utils.log import agent_logger, team_logger, workflow_logger

LOGGERS_DO_AGNO = (agent_logger, team_logger, workflow_logger)
LOGGERS_DE_REDE = ("httpx", "httpcore", "httpx2", "httpcore2", openai.__name__)
CHAMADA_RECUSADA = re.compile(
    r"Could not run function"
    r"|Unable to decode function arguments"
    r"|Function arguments are not"
    r"|Unable to parsing function arguments"
    r"|Function .* not found",
    re.DOTALL,
)


def sem_argumentos(registro: logging.LogRecord) -> bool:
    if registro.levelno < logging.INFO:
        return False
    mensagem = registro.msg
    if isinstance(mensagem, BaseException):
        fixa = f"Agno: {type(mensagem).__name__}"
    elif CHAMADA_RECUSADA.match(str(mensagem)):
        fixa = "Agno: chamada de ferramenta recusada"
    else:
        return True
    registro.msg, registro.args = fixa, ()
    registro.exc_info = registro.exc_text = None
    return True


def proteger_logs() -> None:
    for nome in LOGGERS_DE_REDE:
        logging.getLogger(nome).setLevel(logging.WARNING)
    for logger in LOGGERS_DO_AGNO:
        logger.addFilter(sem_argumentos)


def configurar_logs(nivel: str) -> None:
    raiz = logging.getLogger("athena")
    nome = nivel.strip().upper()
    raiz.setLevel(nome if nome in logging.getLevelNamesMapping() else logging.INFO)
    if not raiz.handlers:
        manipulador = logging.StreamHandler()
        manipulador.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        raiz.addHandler(manipulador)
    proteger_logs()
