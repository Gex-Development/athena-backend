from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

from athena.config.painel import ConfiguracaoInvalida, ler_configuracao

CHAVE = "redator"


class RedatorIndisponivel(Exception):
    pass


class ConfiguracaoRedator(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, hide_input_in_errors=True
    )

    modelo: str = Field(min_length=1)
    esforco: Literal["minimal", "low", "medium", "high"] | None
    temperatura: float = Field(ge=0, le=2)
    max_tokens: int = Field(ge=500, le=8000)
    ligado: bool


def ler_configuracao_do_redator(engine: Engine) -> ConfiguracaoRedator:
    try:
        configuracao = ler_configuracao(engine, CHAVE, ConfiguracaoRedator)
    except ConfiguracaoInvalida as falha:
        raise RedatorIndisponivel(f"configuração inválida: {falha}") from None
    if configuracao is None:
        raise RedatorIndisponivel("o modelo do redator não está configurado")
    if not configuracao.ligado:
        raise RedatorIndisponivel("o redator está desligado na configuração")
    return configuracao
