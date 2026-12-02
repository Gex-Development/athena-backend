import json
from contextlib import nullcontext

from pydantic import BaseModel, ValidationError
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DataError, IntegrityError

LER = text("SELECT valor FROM athena.configuracao WHERE chave = :chave")
GRAVAR = text(
    "INSERT INTO athena.configuracao (chave, valor, alterado_por) "
    "VALUES (:chave, CAST(:valor AS jsonb), :por) ON CONFLICT (chave) DO UPDATE "
    "SET valor = EXCLUDED.valor, alterado_por = EXCLUDED.alterado_por"
)
RECUSADO = (DataError, IntegrityError, ValueError)


class ConfiguracaoInvalida(Exception):
    pass


def campo_com_erro(modelo: type[BaseModel], caminho: tuple[int | str, ...]) -> str:
    if not caminho:
        return "formato geral"
    return str(caminho[0]) if caminho[0] in modelo.model_fields else "campo desconhecido"


def ler_configuracao[T: BaseModel](
    banco: Engine | Connection, chave: str, modelo: type[T]
) -> T | None:
    with nullcontext(banco) if isinstance(banco, Connection) else banco.connect() as conexao:
        linha = conexao.execute(LER, {"chave": chave}).first()
    if linha is None:
        return None
    try:
        return modelo.model_validate(linha.valor)
    except ValidationError as falha:
        campos = sorted({campo_com_erro(modelo, erro["loc"]) for erro in falha.errors()})
        raise ConfiguracaoInvalida(f"{chave}: valor inválido em {', '.join(campos)}") from None


def gravar_configuracao(banco: Engine | Connection, chave: str, valor: BaseModel, por: str) -> None:
    try:
        bruto = valor.model_dump_json(warnings="error")
        if type(valor).model_validate(json.loads(bruto)) != valor:
            raise ValueError
        with nullcontext(banco) if isinstance(banco, Connection) else banco.begin() as conexao:
            conexao.execute(GRAVAR, {"chave": chave, "valor": bruto, "por": por})
    except RECUSADO:
        raise ConfiguracaoInvalida(f"{chave}: o valor não pode ser gravado") from None
