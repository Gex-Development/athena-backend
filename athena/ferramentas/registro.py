import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agno.tools.function import Function

from athena.config.logs import proteger_logs

logger = logging.getLogger("athena.ferramentas")

FALHA = "A ferramenta falhou agora. Avise o analista e não invente o conteúdo."
CORTE = "… [resultado cortado]"
NOME = re.compile(r"[a-zA-Z0-9_-]{1,64}")


class ErroEntrada(ValueError):
    pass


@dataclass(frozen=True)
class Ferramenta:
    nome: str
    descricao: str
    propriedades: Mapping[str, Any]
    executar: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    obrigatorias: tuple[str, ...] = ()
    limite: int = 16_000

    def __post_init__(self) -> None:
        if not NOME.fullmatch(self.nome):
            raise ValueError("nome de ferramenta inválido")
        if not set(self.obrigatorias) <= set(self.propriedades):
            raise ValueError(f"{self.nome}: entrada obrigatória que não foi declarada")
        if self.limite < 1:
            raise ValueError(f"{self.nome}: o limite precisa ser positivo")


def _json(saida: Mapping[str, Any]) -> str:
    if not isinstance(saida, Mapping):
        raise TypeError
    texto = json.dumps(dict(saida), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return texto.encode(errors="replace").decode()


def rodar(ferramenta: Ferramenta, argumentos: Mapping[str, Any]) -> str:
    try:
        texto = _json(ferramenta.executar(argumentos))
    except ErroEntrada as falha:
        texto = _json({"erro": str(falha)})
    except Exception as falha:
        logger.warning("%s falhou: %s", ferramenta.nome, type(falha).__name__)
        return _json({"erro": FALHA})
    return texto if len(texto) <= ferramenta.limite else texto[: ferramenta.limite] + CORTE


def funcao_do_agno(ferramenta: Ferramenta) -> Function:
    proteger_logs()

    def executar(**argumentos: Any) -> str:
        return rodar(ferramenta, argumentos)

    return Function(
        name=ferramenta.nome,
        description=ferramenta.descricao,
        parameters={
            "type": "object",
            "additionalProperties": False,
            "properties": dict(ferramenta.propriedades),
            "required": list(ferramenta.obrigatorias),
        },
        strict=False,
        entrypoint=executar,
        skip_entrypoint_processing=True,
        has_side_effects=False,
    )
