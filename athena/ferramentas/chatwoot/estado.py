import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from typing import Annotated, Any, NamedTuple

from pydantic import AfterValidator, ConfigDict, ValidationError, WrapValidator
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from athena.eventos.registro import TipoEvento, registrar
from athena.ferramentas.chatwoot.modelos import Id
from athena.ferramentas.chatwoot.travas import Alvo
from athena.ferramentas.contratos import EntradaGravacao, Modelo, so_finitos

DO_HUMANO = "do_humano"
TENTADAS = "tentadas"
LIDOS = "lidos"
CELULA = "celula"
LER = text(
    f"SELECT atributos - '{DO_HUMANO}' - '{TENTADAS}' - '{LIDOS}' AS atributos, "
    "etiquetas, times, "
    f"COALESCE(atributos -> '{DO_HUMANO}', '[]') AS {DO_HUMANO}, "
    f"COALESCE(atributos -> '{TENTADAS}', '[]') AS {TENTADAS}, "
    f"COALESCE(atributos -> '{LIDOS}', '[]') AS {LIDOS} "
    "FROM athena.chatwoot_gravacoes WHERE conversa_id = :conversa"
)
SALVAR = text(
    "INSERT INTO athena.chatwoot_gravacoes (conversa_id, atributos, etiquetas, times) "
    "SELECT :conversa, atributos, etiquetas, times "
    "FROM jsonb_populate_record(CAST(NULL AS athena.chatwoot_gravacoes), CAST(:dados AS jsonb)) "
    "ON CONFLICT (conversa_id) DO UPDATE SET atributos = EXCLUDED.atributos, "
    "etiquetas = EXCLUDED.etiquetas, times = EXCLUDED.times"
)
LER_NOTAS = text(
    "SELECT mensagem_id, nota_sha256, nota_id "
    "FROM athena.chatwoot_notas WHERE conversa_id = :conversa"
)
SALVAR_NOTA = text(
    "INSERT INTO athena.chatwoot_notas (conversa_id, mensagem_id, nota_sha256, nota_id) "
    "VALUES (:conversa, :mensagem, :sha256, :id) "
    "ON CONFLICT (conversa_id, mensagem_id) DO UPDATE SET "
    "nota_sha256 = EXCLUDED.nota_sha256, nota_id = EXCLUDED.nota_id"
)
SHA256 = re.compile("[0-9a-f]{64}")
FORA_DO_BANCO = re.compile(r"\\u0000|[\ud800-\udfff]")
FIM_DO_BIGINT = 2**63
CHAVE = "hashtextextended(:trava, 0)"


class GravacaoEmCurso(Exception):
    pass


def _sem_chave_no_erro(dados: Any, validar: Callable[[Any], Any]) -> Any:
    try:
        return so_finitos(validar(dados))
    except ValidationError:
        pass
    raise ValueError("atributos fora do formato")


class UltimaGravacao(Modelo):
    model_config = ConfigDict(frozen=True)

    atributos: Annotated[
        dict[str, list[str | int | float | bool | None]], WrapValidator(_sem_chave_no_erro)
    ] = {}
    etiquetas: list[str] = []
    times: Annotated[list[Id | None], AfterValidator(so_finitos)] = []
    do_humano: list[str] = []
    tentadas: list[str] = []
    lidos: list[str] = []


class Nota(NamedTuple):
    sha256: str
    id: int | None = None


def _conferir_numeros(*numeros: object) -> None:
    if any(type(n) is not int or not 0 < n < FIM_DO_BIGINT for n in numeros):
        raise ValueError("número de conversa, mensagem ou nota fora do formato")


def ler_ultima(conexao: Connection, conversa: int) -> UltimaGravacao:
    _conferir_numeros(conversa)
    linha = conexao.execute(LER, {"conversa": conversa}).mappings().one_or_none()
    return UltimaGravacao.model_validate(dict(linha)) if linha else UltimaGravacao()


def salvar(conexao: Connection, conversa: int, gravacao: UltimaGravacao) -> None:
    _conferir_numeros(conversa)
    conferida = UltimaGravacao.model_validate(dict(gravacao))
    colunas = conferida.model_dump()
    colunas["atributos"] |= {nome: colunas.pop(nome) for nome in (DO_HUMANO, TENTADAS, LIDOS)}
    dados = json.dumps(colunas, ensure_ascii=False)
    if FORA_DO_BANCO.search(dados.replace("\\\\", "")):
        raise ValueError("o banco não guarda caractere nulo nem incompleto")
    conexao.execute(SALVAR, {"conversa": conversa, "dados": dados})


def lidos_de(ultima: UltimaGravacao) -> dict[str, str]:
    pares = (item.partition("=") for item in ultima.lidos)
    return {chave: valor for chave, _, valor in pares}


def com_a_leitura(ultima: UltimaGravacao, atributos: Mapping[str, object]) -> UltimaGravacao:
    lidos = lidos_de(ultima) | {chave: _normal(valor) for chave, valor in atributos.items()}
    return ultima.model_copy(update={LIDOS: [f"{c}={valor}" for c, valor in lidos.items()]})


def ler_lidos(engine: Engine, conversa: int) -> dict[str, str]:
    with engine.connect() as conexao:
        return lidos_de(ler_ultima(conexao, conversa))


def ler_notas(conexao: Connection, conversa: int) -> dict[int, Nota]:
    _conferir_numeros(conversa)
    linhas = conexao.execute(LER_NOTAS, {"conversa": conversa})
    return {mensagem: Nota(sha256, nota_id) for mensagem, sha256, nota_id in linhas}


def salvar_nota(conexao: Connection, conversa: int, mensagem: int, nota: Nota) -> None:
    _conferir_numeros(conversa, mensagem, *([] if nota.id is None else [nota.id]))
    if not isinstance(nota.sha256, str) or not SHA256.fullmatch(nota.sha256):
        raise ValueError("a nota só é guardada pelo SHA-256")
    conexao.execute(SALVAR_NOTA, {"conversa": conversa, "mensagem": mensagem, **nota._asdict()})


@contextmanager
def trava_da_conversa(engine: Engine, conversa: int) -> Iterator[Connection]:
    _conferir_numeros(conversa)
    parametros = {"trava": f"chatwoot_gravacoes:{conversa}"}
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conexao:
        pegou = conexao.execute(text(f"SELECT pg_try_advisory_lock({CHAVE})"), parametros)
        if not pegou.scalar_one():
            raise GravacaoEmCurso("outra gravação desta conversa está em curso")
        try:
            yield conexao
        finally:
            try:
                conexao.execute(text(f"SELECT pg_advisory_unlock({CHAVE})"), parametros)
            except SQLAlchemyError:
                conexao.invalidate()


def _normal(valor: object) -> str:
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return "" if valor is None else str(valor).strip()


def _recusar_texto_solto(nomes: Iterable[str]) -> None:
    if isinstance(nomes, str):
        raise TypeError("esperava uma lista de nomes, não um texto")


def atributos_do_humano(chaves: Iterable[str], alvo: Alvo, ultima: UltimaGravacao) -> set[str]:
    _recusar_texto_solto(chaves)
    return {
        chave
        for chave in chaves
        if chave in ultima.do_humano
        or _normal(alvo.atributos.get(chave))
        not in {_normal(valor) for valor in ultima.atributos.get(chave) or [None]}
    }


def nome_da_etiqueta(etiqueta: str) -> str:
    return f"etiqueta:{etiqueta}"


def etiquetas_tiradas(etiquetas: Iterable[str], alvo: Alvo, ultima: UltimaGravacao) -> set[str]:
    _recusar_texto_solto(etiquetas)
    sumiram = {*ultima.etiquetas} - {*alvo.etiquetas}
    return {e for e in etiquetas if e in sumiram or nome_da_etiqueta(e) in ultima.do_humano}


def celula_do_humano(alvo: Alvo, ultima: UltimaGravacao) -> bool:
    return CELULA in ultima.do_humano or alvo.time not in (ultima.times or [None])


def _chegou(time: int | None, times: list[int | None]) -> bool:
    return time in times[-1:] or time is not None and time in times


def marcar_troca(conexao: Connection, conversa: int, time: int) -> None:
    dados = {"passo": "entrada", "acao": "tentou_time", "time": time}
    registrar(conexao, conversa, TipoEvento.PASSO, dados=dados)


def com_o_que_chegou(alvo: Alvo, ultima: UltimaGravacao) -> UltimaGravacao:
    chegaram = {*ultima.tentadas} & {*alvo.etiquetas}
    mudancas = {
        "atributos": {
            chave: valores[-1:]
            if valores and _normal(alvo.atributos.get(chave)) == _normal(valores[-1])
            else valores
            for chave, valores in ultima.atributos.items()
        },
        "etiquetas": sorted({*ultima.etiquetas} | chegaram),
        "tentadas": sorted({*ultima.tentadas} - chegaram),
        "times": [alvo.time] if _chegou(alvo.time, ultima.times) else ultima.times,
    }
    return ultima.model_copy(update=mudancas)


def campos_do_humano(entrada: EntradaGravacao, alvo: Alvo, ultima: UltimaGravacao) -> list[str]:
    nomes = {*ultima.do_humano}
    nomes |= atributos_do_humano({*ultima.atributos, *entrada.atributos}, alvo, ultima)
    nomes |= {nome_da_etiqueta(e) for e in etiquetas_tiradas(ultima.etiquetas, alvo, ultima)}
    if (ultima.times or entrada.celula) and celula_do_humano(alvo, ultima):
        nomes.add(CELULA)
    return sorted(nomes)
