import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from agno.knowledge.knowledge import Knowledge
from sqlalchemy import Connection, Engine, Row, text

from athena.conhecimento.carga import TRAVAR, Pares, SecaoNaoGravada, dominios, gravar_secao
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
PRAZO_DA_VOLTA = 60.0
LINHA = text("SELECT regra, apagada, do_arquivo FROM athena.regras WHERE titulo = :titulo")
GRAVAR = text(
    "INSERT INTO athena.regras (titulo, regra, alterado_por) "
    "VALUES (:titulo, :regra, :por) "
    "ON CONFLICT (titulo) DO UPDATE "
    "SET regra = EXCLUDED.regra, alterado_por = EXCLUDED.alterado_por"
)
APAGAR = text(
    "INSERT INTO athena.regras (titulo, regra, alterado_por, apagada, do_arquivo) "
    "VALUES (:titulo, :regra, :por, true, :do_arquivo) "
    "ON CONFLICT (titulo) DO UPDATE "
    "SET regra = EXCLUDED.regra, alterado_por = EXCLUDED.alterado_por, apagada = true, "
    "do_arquivo = EXCLUDED.do_arquivo"
)
RESTAURAR = text(
    "UPDATE athena.regras SET apagada = false, alterado_por = :por WHERE titulo = :titulo"
)
TODAS = text("SELECT titulo, regra, apagada FROM athena.regras ORDER BY titulo")
TITULOS = text("SELECT titulo FROM athena.regras")
DO_ARQUIVO = text("DELETE FROM athena.regras WHERE titulo = ANY(:titulos)")
SO_DO_PAINEL = text(
    "UPDATE athena.regras SET apagada = true, alterado_por = :por WHERE titulo = ANY(:titulos)"
)
REGISTRAR = text(
    "INSERT INTO athena.regras_historico "
    "(titulo, antes, depois, alterado_por, acao) "
    "VALUES (:titulo, :antes, :depois, :por, :acao)"
)
HISTORICO = text(
    "SELECT id, titulo, antes, depois, alterado_por, alterado_em, acao "
    "FROM athena.regras_historico "
    "WHERE (CAST(:titulo AS text) IS NULL OR titulo = :titulo) "
    "AND (CAST(:antes_de AS bigint) IS NULL OR id < :antes_de) "
    "ORDER BY id DESC LIMIT :limite"
)

type Acao = Literal["editar", "apagar", "restaurar"]


class RegraInvalida(ValueError):
    pass


class PrazoDaVolta(SecaoNaoGravada):
    pass


class RegraNaoEncontrada(LookupError):
    pass


class RegraApagada(ValueError):
    pass


class TituloParecido(ValueError):
    def __init__(self, existente: str) -> None:
        super().__init__(existente)
        self.existente = existente


@dataclass(frozen=True)
class Alteracao:
    id: int
    titulo: str
    antes: str | None
    depois: str | None
    alterado_por: str
    alterado_em: datetime
    acao: Acao


@dataclass(frozen=True)
class Volta:
    voltaram: int
    sairam: int

    def __bool__(self) -> bool:
        return bool(self.voltaram or self.sairam)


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


def quem_e(titulo: str, por: str) -> tuple[str, str]:
    nome, autor = limpar_titulo(titulo), por.strip()
    if not nome or not autor or "\x00" in nome + autor:
        raise RegraInvalida("a mudança precisa do título e de quem fez")
    return nome, autor


def recarregar(base: Knowledge, secao: Secao, pares: Pares) -> None:
    if base.get_content()[1]:
        gravar_secao(base, secao, dict(pares)[secao], dominios(pares))


def tirar_da_base(base: Knowledge, titulo: str) -> None:
    for conteudo in base.get_content()[0]:
        if conteudo.name == titulo and not base.remove_content_by_id(conteudo.id):
            raise SecaoNaoGravada("a seção apagada não saiu da base")


def no_prazo(fim: float) -> None:
    if time.monotonic() > fim:
        raise PrazoDaVolta("a volta ao original passou do prazo")


def recusar_parecido(conexao: Connection, nome: str) -> None:
    salvos = conexao.execute(TITULOS).scalars()
    chave = normalizar(nome)
    for existente in (*(secao.titulo for secao in secoes_do_arquivo()), *salvos):
        if existente != nome and normalizar(existente) == chave:
            raise TituloParecido(existente)


def ler_linha(conexao: Connection, nome: str) -> Row[Any] | None:
    return conexao.execute(LINHA, {"titulo": nome}).one_or_none()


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
        linha = ler_linha(conexao, nome)
        if linha is not None and linha.apagada:
            raise RegraApagada("a regra está apagada: restaure antes de editar")
        antes = {s.titulo: s.texto for s in secoes_atuais(conexao)}.get(nome)
        if antes == corpo:
            return False
        dados = {"titulo": nome, "regra": corpo, "por": autor}
        conexao.execute(GRAVAR, dados)
        Registro(conexao, autor)(nome, antes, corpo, "editar")
        if base is not None:
            recarregar(base, Secao(nome, corpo), regras_etiquetadas(conexao))
    return True


def apagar_regra(
    engine: Engine,
    titulo: str,
    por: str,
    base: Knowledge | None = None,
) -> bool:
    nome, autor = quem_e(titulo, por)
    with engine.begin() as conexao:
        conexao.execute(TRAVAR)
        linha = ler_linha(conexao, nome)
        if linha is not None and linha.apagada:
            return False
        texto = {s.titulo: s.texto for s in secoes_atuais(conexao)}.get(nome)
        if texto is None:
            raise RegraNaoEncontrada(nome)
        original = {s.titulo: s.texto for s in secoes_do_arquivo()}.get(nome)
        dados = {"titulo": nome, "regra": texto, "por": autor}
        conexao.execute(APAGAR, dados | {"do_arquivo": texto == original})
        Registro(conexao, autor)(nome, texto, None, "apagar")
        if base is not None:
            tirar_da_base(base, nome)
    return True


def restaurar_regra(
    engine: Engine,
    titulo: str,
    por: str,
    base: Knowledge | None = None,
) -> bool:
    nome, autor = quem_e(titulo, por)
    with engine.begin() as conexao:
        conexao.execute(TRAVAR)
        linha = ler_linha(conexao, nome)
        if linha is None or not linha.apagada:
            if nome in {secao.titulo for secao in secoes_atuais(conexao)}:
                return False
            raise RegraNaoEncontrada(nome)
        original = {s.titulo: s.texto for s in secoes_do_arquivo()}.get(nome)
        volta = original if linha.do_arquivo and original is not None else linha.regra
        if volta == original:
            conexao.execute(DO_ARQUIVO, {"titulos": [nome]})
        else:
            conexao.execute(RESTAURAR, {"titulo": nome, "por": autor})
        Registro(conexao, autor)(nome, None, volta, "restaurar")
        if base is not None:
            recarregar(base, Secao(nome, volta), regras_etiquetadas(conexao))
    return True


def voltar_ao_original(
    engine: Engine,
    por: str,
    base: Knowledge | None = None,
    ao_contar: Callable[[Volta], None] | None = None,
) -> Volta:
    autor = por.strip()
    if not autor or "\x00" in autor:
        raise RegraInvalida("a mudança precisa de quem fez")
    do_arquivo = {secao.titulo: secao.texto for secao in secoes_do_arquivo()}
    with engine.begin() as conexao:
        conexao.execute(TRAVAR)
        linhas = conexao.execute(TODAS).all()
        registrar = Registro(conexao, autor)
        voltam: list[Secao] = []
        saem: list[str] = []
        for linha in linhas:
            original = do_arquivo.get(linha.titulo)
            if original is not None and linha.apagada:
                registrar(linha.titulo, None, original, "restaurar")
            elif original is not None and linha.regra != original:
                registrar(linha.titulo, linha.regra, original, "editar")
            elif original is None and not linha.apagada:
                registrar(linha.titulo, linha.regra, None, "apagar")
                saem.append(linha.titulo)
            if original is not None and (linha.apagada or linha.regra != original):
                voltam.append(Secao(linha.titulo, original))
        conexao.execute(DO_ARQUIVO, {"titulos": list(do_arquivo)})
        conexao.execute(SO_DO_PAINEL, {"titulos": saem, "por": autor})
        volta = Volta(len(voltam), len(saem))
        if ao_contar:
            ao_contar(volta)
        if base is not None:
            pares, fim = regras_etiquetadas(conexao), time.monotonic() + PRAZO_DA_VOLTA
            for secao in voltam:
                no_prazo(fim)
                recarregar(base, secao, pares)
            for titulo in saem:
                no_prazo(fim)
                tirar_da_base(base, titulo)
    return volta


def ler_historico(
    engine: Engine,
    titulo: str | None = None,
    antes_de: int | None = None,
    limite: int | None = None,
) -> list[Alteracao]:
    filtros = {"titulo": titulo, "antes_de": antes_de, "limite": limite}
    with engine.connect() as conexao:
        linhas = conexao.execute(HISTORICO, filtros).all()
    return [Alteracao(*linha) for linha in linhas]
