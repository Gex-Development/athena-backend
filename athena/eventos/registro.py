import json
import re
import unicodedata
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text


class TipoEvento(StrEnum):
    RECEBIDA = "recebida"
    BARRADA_FLOOD = "barrada_flood"
    CLASSIFICADA = "classificada"
    PEDIDO_BUSCADO = "pedido_buscado"
    SUGERIDA = "sugerida"
    CHECAGEM_BARROU = "checagem_barrou"
    ENVIADA = "enviada"
    DEVOLVIDA_HUMANO = "devolvida_humano"
    FEEDBACK = "feedback"
    CONTROLE_ALTERADO = "controle_alterado"
    PASSO = "passo"
    FALHOU = "falhou"


class Evento(BaseModel):
    id: str
    conversaId: int | None
    tipo: TipoEvento
    emUtc: datetime
    versaoCatalogo: str | None = None
    duracaoMs: int | None = None
    dados: dict[str, Any] = {}


GLOBAIS = frozenset({TipoEvento.CONTROLE_ALTERADO, TipoEvento.PASSO, TipoEvento.FALHOU})
PREFIXO_PROIBIDO = re.compile(
    "address|assunto|body|celular|cep|cliente|cnpj|comentario|content|conteudo|corpo|cpf|customer|"
    "email|endereco|firstname|fone|fullname|lastname|mail|mensage|message|mobile|msg|name|nome|"
    "phone|resumo|sobrenome|ssn|subject|surname|telefone|text|username|whatsapp"
)
PALAVRA = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+[.\u3002][^\s@]+")
TELEFONE = re.compile(r"\d[\d\W_]{8,}\d")
MODELO_COM_DATA = re.compile(
    r"([a-z][\w./-]*)-20\d\d(-?)[01]\d\2[0-3]\d(?::[a-z]{1,20})?", re.ASCII | re.IGNORECASE
)
MENOR_TELEFONE = 10**9
MAIOR_CODIGO = 120
MAIOR_CONTAGEM = 9999
MAIOR_NIVEL = 20
LOTE = 5000
RECUSA = "evento não guarda texto nem dado pessoal"
FORMATO = "evento só guarda objeto com número, código, lista e objeto"
ERROS_DE_JSON = (TypeError, ValueError, OverflowError, RecursionError)


def chave_proibida(chave: str) -> bool:
    limpa = "".join(c for c in unicodedata.normalize("NFKD", chave) if not unicodedata.combining(c))
    palavras = [palavra.lower() for palavra in PALAVRA.findall(limpa)]
    return any(PREFIXO_PROIBIDO.match("".join(palavras[i:])) for i in range(len(palavras)))


def parece_dado_pessoal(valor: Any) -> bool:
    if isinstance(valor, str):
        if len(valor) > MAIOR_CODIGO or " " in valor or not valor.isprintable():
            return True
        comum = unicodedata.normalize("NFKC", valor)
        return any(regra.search(comum) for regra in (EMAIL, TELEFONE))
    return isinstance(valor, int | float) and abs(valor) >= MENOR_TELEFONE


def conferir_sem_dado_pessoal(dados: Any, nivel: int = 0) -> None:
    if nivel > MAIOR_NIVEL or parece_dado_pessoal(dados):
        raise ValueError(RECUSA)
    if isinstance(dados, dict):
        for chave, valor in dados.items():
            livre = valor is None or isinstance(valor, int) and 0 <= valor <= MAIOR_CONTAGEM
            if parece_dado_pessoal(chave) or (chave_proibida(chave) and not livre):
                raise ValueError(RECUSA)
            if chave == "modelo" and isinstance(valor, str) and len(valor) <= MAIOR_CODIGO:
                com_data = MODELO_COM_DATA.fullmatch(valor)
                valor = com_data[1] if com_data else valor
            conferir_sem_dado_pessoal(valor, nivel + 1)
    elif isinstance(dados, list):
        for valor in dados:
            conferir_sem_dado_pessoal(valor, nivel + 1)


def converter(valor: Any) -> Any:
    if isinstance(valor, Decimal):
        return float(valor)
    raise TypeError


def preparar(dados: dict[str, Any] | None) -> str:
    bruto = {} if dados is None else dados
    try:
        limpo = json.loads(json.dumps(bruto, default=converter, allow_nan=False))
    except ERROS_DE_JSON:
        raise ValueError(FORMATO) from None
    if not isinstance(limpo, dict):
        raise ValueError(FORMATO)
    conferir_sem_dado_pessoal(limpo)
    return json.dumps(limpo)


def registrar(
    banco: Engine | Connection,
    conversa_id: int | None,
    tipo: TipoEvento,
    *,
    versao_catalogo: str | None = None,
    duracao_ms: int | None = None,
    dados: dict[str, Any] | None = None,
) -> int:
    if conversa_id is None and tipo not in GLOBAIS:
        raise ValueError("só evento global pode ficar sem conversa")
    conferir_sem_dado_pessoal(versao_catalogo)
    texto = preparar(dados)
    with nullcontext(banco) if isinstance(banco, Connection) else banco.begin() as conexao:
        return conexao.execute(
            text(
                "INSERT INTO athena.eventos "
                "(conversa_id, tipo, versao_catalogo, duracao_ms, dados) "
                "VALUES (:conversa, :tipo, :versao, :duracao, CAST(:dados AS jsonb)) RETURNING id"
            ),
            {
                "conversa": conversa_id,
                "tipo": tipo.value,
                "versao": versao_catalogo,
                "duracao": duracao_ms,
                "dados": texto,
            },
        ).scalar_one()


def listar(
    engine: Engine,
    *,
    conversa_id: int | None = None,
    tipo: TipoEvento | None = None,
    desde: datetime | None = None,
    antes_de_id: int | None = None,
    limite: int = 50,
) -> list[Evento]:
    filtros = ["TRUE"]
    parametros: dict[str, Any] = {"limite": limite}
    for coluna, valor, condicao in (
        ("conversa", conversa_id, "conversa_id = :conversa"),
        ("tipo", tipo.value if tipo else None, "tipo = :tipo"),
        ("desde", desde, "em_utc >= :desde"),
        ("antes", antes_de_id, "id < :antes"),
    ):
        if valor is not None:
            filtros.append(condicao)
            parametros[coluna] = valor
    with engine.connect() as conexao:
        linhas = conexao.execute(
            text(
                "SELECT id, conversa_id, tipo, em_utc, versao_catalogo, duracao_ms, dados "
                f"FROM athena.eventos WHERE {' AND '.join(filtros)} "
                "ORDER BY id DESC LIMIT :limite"
            ),
            parametros,
        ).all()
    return [
        Evento(
            id=str(linha.id),
            conversaId=linha.conversa_id,
            tipo=linha.tipo,
            emUtc=linha.em_utc,
            versaoCatalogo=linha.versao_catalogo,
            duracaoMs=linha.duracao_ms,
            dados=linha.dados,
        )
        for linha in linhas
    ]


def apagar_antigos(engine: Engine, dias: int) -> int:
    limite = datetime.now(UTC) - timedelta(days=dias)
    comando = text(
        "DELETE FROM athena.eventos WHERE id IN "
        "(SELECT id FROM athena.eventos WHERE em_utc < :limite ORDER BY em_utc LIMIT :lote)"
    )
    total = 0
    while True:
        with engine.begin() as conexao:
            apagados = conexao.execute(comando, {"limite": limite, "lote": LOTE}).rowcount
        total += apagados
        if apagados < LOTE:
            return total
