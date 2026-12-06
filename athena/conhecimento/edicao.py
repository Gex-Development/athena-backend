from dataclasses import dataclass
from typing import Literal

from agno.knowledge.knowledge import Knowledge
from sqlalchemy import Connection, Engine, text

from athena.conhecimento.carga import TRAVAR, Pares, dominios, gravar_secao
from athena.conhecimento.padroes import (
    TITULO,
    Secao,
    limpar_titulo,
    normalizar,
    secoes_do_arquivo,
)
from athena.conhecimento.regras import regras_etiquetadas, secoes_atuais

MAX_TITULO = 200
MAX_CARACTERES = 20_000
GRAVAR = text(
    "INSERT INTO athena.regras (titulo, regra, alterado_por) "
    "VALUES (:titulo, :regra, :por) "
    "ON CONFLICT (titulo) DO UPDATE "
    "SET regra = EXCLUDED.regra, alterado_por = EXCLUDED.alterado_por"
)
TITULOS = text("SELECT titulo FROM athena.regras")
REGISTRAR = text(
    "INSERT INTO athena.regras_historico "
    "(titulo, antes, depois, alterado_por, acao) "
    "VALUES (:titulo, :antes, :depois, :por, :acao)"
)

type Acao = Literal["editar", "apagar", "restaurar"]


class RegraInvalida(ValueError):
    pass


class TituloParecido(ValueError):
    def __init__(self, existente: str) -> None:
        super().__init__(existente)
        self.existente = existente


@dataclass(frozen=True)
class Registro:
    conexao: Connection
    autor: str

    def __call__(self, nome: str, antes: str | None, depois: str | None, acao: Acao) -> None:
        dados = {"titulo": nome, "antes": antes, "depois": depois, "acao": acao}
        self.conexao.execute(REGISTRAR, dados | {"por": self.autor})


def conferir(titulo: str, texto: str, por: str) -> tuple[str, str, str]:
    nome, corpo, autor = limpar_titulo(titulo), "\n".join(texto.strip().splitlines()), por.strip()
    if not nome or not corpo or not autor:
        raise RegraInvalida("a regra precisa de título, texto e de quem salvou")
    if "\x00" in nome + corpo + autor:
        raise RegraInvalida("a regra tem um caractere que o banco não guarda")
    cabeca = TITULO.fullmatch(corpo.partition("\n")[0])
    do_cabecalho = limpar_titulo(cabeca[2]) if cabeca else ""
    if not cabeca:
        corpo = f"### {nome}\n\n{corpo}"
    elif do_cabecalho != nome and not nome.endswith(f" · {do_cabecalho}"):
        raise RegraInvalida("o texto começa com o título de outra regra")
    elif not corpo.partition("\n")[2].strip():
        raise RegraInvalida("a regra precisa de texto além da linha de título")
    if len(nome) > MAX_TITULO or len(corpo) > MAX_CARACTERES:
        limites = f"{MAX_TITULO} caracteres no título e {MAX_CARACTERES} no texto"
        raise RegraInvalida(f"a regra passa do limite de {limites}")
    return nome, corpo, autor


def recarregar(base: Knowledge, secao: Secao, pares: Pares) -> None:
    if base.get_content()[1]:
        gravar_secao(base, secao, dict(pares)[secao], dominios(pares))


def recusar_parecido(conexao: Connection, nome: str) -> None:
    salvos = conexao.execute(TITULOS).scalars()
    chave = normalizar(nome)
    for existente in (*(secao.titulo for secao in secoes_do_arquivo()), *salvos):
        if existente != nome and normalizar(existente) == chave:
            raise TituloParecido(existente)


def salvar_regra(
    engine: Engine,
    titulo: str,
    texto: str,
    por: str,
    base: Knowledge | None = None,
) -> bool:
    nome, corpo, autor = conferir(titulo, texto, por)
    with engine.begin() as conexao:
        conexao.execute(TRAVAR)
        recusar_parecido(conexao, nome)
        antes = {s.titulo: s.texto for s in secoes_atuais(conexao)}.get(nome)
        if antes == corpo:
            return False
        dados = {"titulo": nome, "regra": corpo, "por": autor}
        conexao.execute(GRAVAR, dados)
        Registro(conexao, autor)(nome, antes, corpo, "editar")
        if base is not None:
            recarregar(base, Secao(nome, corpo), regras_etiquetadas(conexao))
    return True
