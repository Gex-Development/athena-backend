from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import unquote, urlsplit

from pydantic import (
    AliasChoices,
    AliasPath,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
)

from athena.ferramentas.celula import ATRIBUTO_48H
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot

LIMITE_DA_DATA = 10_000_000_000
TIPOS_COM_ARQUIVO = ("image", "audio", "video", "file")


def _data(segundos: object) -> datetime:
    if type(segundos) is int and 0 < segundos < LIMITE_DA_DATA:
        return datetime.fromtimestamp(segundos, UTC)
    raise ValueError("data fora do formato")


type Id = Annotated[StrictInt, Field(gt=0, lt=2**63)]
type Data = Annotated[datetime, BeforeValidator(_data)]


class DaApi(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class Contato(DaApi):
    id: Id
    nome: str | None = Field(None, validation_alias="name", repr=False)
    email: str | None = Field(None, repr=False)
    telefone: str | None = Field(None, validation_alias="phone_number", repr=False)


class CaixaDoContato(DaApi):
    id: Id | None = Field(None, validation_alias=AliasPath("inbox", "id"))


class ContatoDaBusca(Contato):
    caixas: tuple[CaixaDoContato, ...] = Field(validation_alias="contact_inboxes")


class Caixa(DaApi):
    id: Id
    nome: str = Field(validation_alias="name")


class Anexo(DaApi):
    tipo: str | None = None
    nome: str | None = Field(None, repr=False)


def _nome_do_arquivo(url: object) -> str | None:
    try:
        partes = urlsplit(str(url))
    except ValueError:
        return None
    return unquote(partes.path.rsplit("/", 1)[-1]) if partes.scheme in ("http", "https") else None


def _anexo(dados: object) -> Anexo:
    dados = dados if isinstance(dados, dict) else {}
    tipo = dados.get("file_type")
    if tipo in TIPOS_COM_ARQUIVO:
        return Anexo(tipo=tipo, nome=_nome_do_arquivo(dados.get("data_url")) or None)
    return Anexo(tipo=tipo if isinstance(tipo, str) else None)


def _anexos(dados: object) -> tuple[Anexo, ...]:
    if isinstance(dados, list | None):
        return tuple(map(_anexo, dados or ()))
    raise ValueError("anexos fora do formato")


class Mensagem(DaApi):
    id: Id
    conversa: Id = Field(validation_alias="conversation_id")
    caixa: Id = Field(validation_alias="inbox_id")
    tipo: StrictInt = Field(ge=0, validation_alias="message_type")
    privada: StrictBool = Field(validation_alias="private")
    texto: str | None = Field(None, validation_alias="content", repr=False)
    criada_em: Data = Field(validation_alias="created_at")
    autor: str | None = Field(None, validation_alias=AliasPath("sender", "type"))
    nome_do_autor: str | None = Field(
        None, validation_alias=AliasPath("sender", "name"), repr=False
    )
    anexos: Annotated[tuple[Anexo, ...], BeforeValidator(_anexos)] = Field(
        (), validation_alias="attachments"
    )


class Conversa(DaApi):
    numero: Id = Field(validation_alias="id")
    conta: Id = Field(validation_alias="account_id")
    caixa: Id = Field(validation_alias="inbox_id")
    status: str | None = None
    time: Id | None = Field(None, validation_alias=AliasPath("meta", "team", "id"))
    responsavel: Id | None = Field(None, validation_alias=AliasPath("meta", "assignee", "id"))
    canal: str | None = Field(None, validation_alias=AliasPath("meta", "channel"))
    contato: Contato | None = Field(None, validation_alias=AliasPath("meta", "sender"))
    criada_em: Data | None = Field(None, validation_alias="created_at")
    ultima_atividade: Data | None = Field(
        None, validation_alias=AliasChoices("last_activity_at", "timestamp")
    )
    etiquetas: tuple[str, ...] | None = Field(None, validation_alias="labels", repr=False)
    codigo_48h: Any = Field(
        None, validation_alias=AliasPath("custom_attributes", ATRIBUTO_48H), repr=False
    )
    celula_gravada: Any = Field(
        None, validation_alias=AliasPath("custom_attributes", "ia_celula"), repr=False
    )
    assunto: Any = Field(
        None, validation_alias=AliasPath("additional_attributes", "mail_subject"), repr=False
    )


def ler[T: DaApi](modelo: type[T], dados: Any) -> T:
    try:
        return modelo.model_validate(dados)
    except ValidationError:
        pass
    raise FalhaChatwoot("resposta_invalida")


def itens_de(dados: Any) -> list[Any]:
    itens = dados.get("payload") if isinstance(dados, dict) else None
    if not isinstance(itens, list):
        raise FalhaChatwoot("resposta_invalida")
    return itens


def ler_lista[T: DaApi](modelo: type[T], dados: Any) -> list[T]:
    return [ler(modelo, item) for item in itens_de(dados)]
