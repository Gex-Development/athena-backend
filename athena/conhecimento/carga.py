import re
import sys
from collections import Counter
from collections.abc import Sequence
from functools import cache

import httpx
from agno.knowledge.content import Content, ContentStatus
from agno.knowledge.knowledge import Knowledge
from agno.knowledge.reader.text_reader import TextReader
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from athena.config.banco import get_engine
from athena.config.logs import configurar_logs
from athena.config.settings import get_settings
from athena.conhecimento.base import EmbedderOpenRouter, montar_base
from athena.conhecimento.padroes import TODOS, Etiqueta, Secao, padroes_etiquetados
from athena.conhecimento.regras import regras_etiquetadas
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.ferramentas.contratos import Canal
from athena.sensor.catalogo import VERSAO_CATALOGO, CatalogoInvalido, carregar

TENTATIVAS = 4
TRAVAR = text("SELECT pg_advisory_xact_lock(hashtext('athena.regras'))")
LIMITE_SEGUNDOS = 60.0
LIMITE_DA_CAUSA = 200
CAUSA = re.compile(r"Provider said: (.+)\. Retrying ", re.DOTALL)

type Pares = Sequence[tuple[Secao, Etiqueta]]
type Dominio = dict[str, frozenset[str]]
type Metadado = dict[str, list[str]]


class SecaoNaoGravada(Exception):
    pass


def dominios(pares: Pares) -> Dominio:
    plataformas = {nome for _, etiqueta in pares for nome in etiqueta.plataformas}
    return {
        "motivos": frozenset(motivo.codigo for motivo in carregar().motivos),
        "canais": frozenset(canal.value for canal in Canal),
        "plataformas": frozenset(plataformas - {TODOS}),
    }


@cache
def dominio_dos_padroes() -> Dominio:
    return dominios(padroes_etiquetados())


def metadado(etiqueta: Etiqueta, dominio: Dominio) -> Metadado:
    listas = {"celulas": [celula.value for celula in etiqueta.celulas]}
    for campo, conhecidos in dominio.items():
        aceitos = set(getattr(etiqueta, campo))
        listas[campo] = sorted(aceitos | conhecidos if TODOS in aceitos else aceitos)
    return listas


def filtro(
    motivo: str | None = None,
    canal: str | None = None,
    plataforma: str | None = None,
    dominio: Dominio | None = None,
) -> Metadado:
    conhecidos = dominio_dos_padroes() if dominio is None else dominio
    pedidos = {"motivos": motivo, "canais": canal, "plataformas": plataforma}
    return {
        campo: [str(valor) if valor in conhecidos[campo] else TODOS]
        for campo, valor in pedidos.items()
        if valor is not None
    }


def causa_da(conteudo: Content) -> str:
    mensagem = (conteudo.status_message or "").strip()
    achada = CAUSA.search(mensagem)
    situacao = conteudo.status.value if conteudo.status else "sem situação"
    return achada[1] if achada else mensagem or f"o conteúdo ficou como {situacao}"


def tem_o_metadado(conteudo: Content, dados: Metadado) -> bool:
    gravado = conteudo.metadata or {}
    return all(gravado.get(campo) == lista for campo, lista in dados.items())


def gravar_secao(
    base: Knowledge, secao: Secao, etiqueta: Etiqueta, dominio: Dominio | None = None
) -> None:
    if not secao.titulo.strip() or not secao.texto.strip():
        raise SecaoNaoGravada("seção sem título ou sem texto")
    dados = metadado(etiqueta, dominio_dos_padroes() if dominio is None else dominio)
    base.insert(
        name=secao.titulo,
        text_content=secao.texto,
        metadata=dados,
        reader=TextReader(chunk=False),
    )
    gravadas = [conteudo for conteudo in base.get_content()[0] if conteudo.name == secao.titulo]
    nova = next((conteudo for conteudo in gravadas if tem_o_metadado(conteudo, dados)), None)
    antigas = [conteudo for conteudo in gravadas if conteudo is not nova]
    if nova is None:
        raise SecaoNaoGravada("o conteúdo não foi registrado")
    if nova.status != ContentStatus.COMPLETED:
        if antigas or not base.vector_db.name_exists(secao.titulo):
            base.remove_content_by_id(nova.id)
        raise SecaoNaoGravada(causa_da(nova))
    for antiga in antigas:
        if not base.remove_content_by_id(antiga.id):
            raise SecaoNaoGravada("a versão anterior não foi apagada")


def explicar(falha: Exception) -> str:
    if isinstance(falha, SecaoNaoGravada):
        return str(falha)
    resumo = str(falha).strip().split("\n", 1)[0][:LIMITE_DA_CAUSA].strip()
    return f"{type(falha).__name__}: {resumo}" if resumo else type(falha).__name__


def apagar_sobras(base: Knowledge, titulos: Counter[str]) -> list[str]:
    sobras = [conteudo for conteudo in base.get_content()[0] if conteudo.name not in titulos]
    return [
        f"{sobra.name}: a seção antiga não foi apagada"
        for sobra in sobras
        if not base.remove_content_by_id(sobra.id)
    ]


def carregar_base(base: Knowledge, pares: Pares) -> list[str]:
    titulos = Counter(secao.titulo for secao, _ in pares)
    repetidos = [f"{titulo}: título repetido" for titulo, vezes in titulos.items() if vezes > 1]
    if repetidos or not pares:
        return repetidos or ["nenhuma seção para carregar"]
    dominio, falhas = dominios(pares), []
    for secao, etiqueta in pares:
        try:
            gravar_secao(base, secao, etiqueta, dominio)
        except Exception as falha:
            falhas.append(f"{secao.titulo}: {explicar(falha)}")
    if falhas:
        return falhas
    try:
        falhas += apagar_sobras(base, titulos)
    except Exception as falha:
        falhas.append(f"seções antigas: {explicar(falha)}")
    return falhas


def executar(engine: Engine, chave: str, cliente: httpx.Client, pares: Pares) -> int:
    medicao = Medicao(passo=Passo.CONHECIMENTO, versao_catalogo=VERSAO_CATALOGO, conversa_id=None)
    embedder = EmbedderOpenRouter(
        chave=chave,
        cliente=cliente,
        ao_gastar=medicao.somar_ia,
        tentativas=TENTATIVAS,
        limite=LIMITE_SEGUNDOS,
    )
    falhas = ["a carga parou antes do fim"]
    try:
        falhas = carregar_base(montar_base(engine, embedder), pares)
    finally:
        medicao.dados = {"secoes": len(pares), "falhas": len(falhas)}
        evento = gravar_medicao(engine, medicao)
    if evento is None:
        falhas.append("o custo da carga não ficou registrado em evento")
    for falha in falhas:
        print(f"FALHOU  {falha}")
    custo = "custo não informado" if medicao.custo_usd is None else f"US$ {medicao.custo_usd:.6f}"
    chamadas = f"{medicao.chamadas_ia} chamada(s) respondida(s)"
    print(f"Carga de {len(pares)} seções: {len(falhas)} falha(s), {chamadas}, {custo}")
    return 1 if falhas else 0


def principal() -> int:
    settings = get_settings()
    configurar_logs(settings.log_level)
    chave = (settings.openrouter_api_key or "").strip()
    if not chave:
        print("FALHOU  falta ATHENA_OPENROUTER_API_KEY")
        return 1
    engine, lidas = get_engine(), False
    try:
        with engine.begin() as conexao, httpx.Client() as cliente:
            conexao.execute(TRAVAR)
            pares, lidas = regras_etiquetadas(conexao), True
            return executar(engine, chave, cliente, pares)
    except CatalogoInvalido as falha:
        print(*(f"FALHOU  {erro}" for erro in falha.erros), sep="\n")
        return 1
    except SQLAlchemyError as falha:
        onde = "a carga parou na base vetorial" if lidas else "as regras não foram lidas do banco"
        print(f"FALHOU  {onde} ({type(falha).__name__})")
        return 1


if __name__ == "__main__":
    sys.exit(principal())
