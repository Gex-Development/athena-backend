from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import (
    AliasChoices,
    AliasPath,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    ValidationError,
)

from athena.ferramentas.chatwoot.rotas import FalhaChatwoot

LIMITE_DA_DATA = 10_000_000_000


def _data(segundos: object) -> datetime:
    if type(segundos) is int and 0 < segundos < LIMITE_DA_DATA:
        return datetime.fromtimestamp(segundos, UTC)
    raise ValueError("data fora do formato")


type Id = Annotated[StrictInt, Field(gt=0)]
type Data = Annotated[datetime, BeforeValidator(_data)]


class DaApi(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class Contato(DaApi):
    id: Id
    nome: str | None = Field(None, validation_alias="name", repr=False)
    email: str | None = Field(None, repr=False)
    telefone: str | None = Field(None, validation_alias="phone_number", repr=False)


class Conversa(DaApi):
    numero: Id = Field(validation_alias="id")
    conta: Id = Field(validation_alias="account_id")
    caixa: Id = Field(validation_alias="inbox_id")
    status: str | None = None
    canal: str | None = Field(None, validation_alias=AliasPath("meta", "channel"))
    contato: Contato | None = Field(None, validation_alias=AliasPath("meta", "sender"))
    criada_em: Data | None = Field(None, validation_alias="created_at")
    ultima_atividade: Data | None = Field(
        None, validation_alias=AliasChoices("last_activity_at", "timestamp")
    )


def ler[T: DaApi](modelo: type[T], dados: Any) -> T:
    try:
        return modelo.model_validate(dados)
    except ValidationError:
        pass
    raise FalhaChatwoot("resposta_invalida")
