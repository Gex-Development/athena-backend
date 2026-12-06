import asyncio
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from agno.db.postgres import PostgresDb
from agno.exceptions import EmbeddingError
from agno.knowledge.embedder.base import Embedder
from agno.knowledge.knowledge import Knowledge
from agno.vectordb.pgvector import PgVector
from agno.vectordb.search import SearchType
from sqlalchemy import Engine

from athena.ia.openrouter import ErroFormato, ErroModelo, custo_informado, enviar

CAMINHO = "/v1/embeddings"
MODELO = "openai/text-embedding-3-large"
DIMENSOES = 1536
PROVEDOR = "openrouter"
NOME = "padroes"
ESQUEMA = "ai"
TABELA_DE_VETORES = "conhecimento_vetores"
TABELA_DE_CONTEUDOS = "agno_knowledge"
IDIOMA = "portuguese"
TENTATIVAS = 2
LIMITE_SEGUNDOS = 8.0
FORA_DO_FORMATO = (IndexError, KeyError, TypeError, ValueError, OverflowError)

type AoGastar = Callable[[float | None, str | None], None]
type Embutido = tuple[list[float], dict[str, Any] | None]


def ler_vetor(dados: dict[str, Any], dimensoes: int | None) -> list[float]:
    try:
        vetor = [float(numero) for numero in dados["data"][0]["embedding"]]
    except FORA_DO_FORMATO:
        raise ErroFormato("a resposta do modelo não trouxe o vetor") from None
    if len(vetor) != dimensoes:
        raise ErroFormato(f"o vetor veio com {len(vetor)} dimensões e a base usa {dimensoes}")
    if not all(map(math.isfinite, vetor)):
        raise ErroFormato("o vetor veio com número inválido")
    return vetor


@dataclass
class EmbedderOpenRouter(Embedder):
    dimensions: int | None = DIMENSOES
    chave: str | None = field(default=None, repr=False)
    cliente: httpx.Client | None = field(default=None, repr=False)
    ao_gastar: AoGastar | None = field(default=None, repr=False)
    ao_falhar: Callable[[ErroModelo], None] | None = field(default=None, repr=False)
    tentativas: int = TENTATIVAS
    limite: float = LIMITE_SEGUNDOS

    def embutir(self, texto: str) -> Embutido:
        if not isinstance(texto, str) or not texto.strip():
            raise ErroModelo("texto vazio não vira vetor")
        chave = (self.chave or "").strip()
        if not chave.isascii():
            raise ErroModelo("a chave do OpenRouter tem caractere inválido")
        corpo = {
            "model": MODELO,
            "input": texto,
            "dimensions": self.dimensions,
            "encoding_format": "float",
        }
        dados = enviar(
            CAMINHO,
            corpo,
            chave=chave or None,
            cliente=self.cliente,
            tentativas=self.tentativas,
            espera=self.limite,
            prazo=time.monotonic() + self.limite,
        )
        uso = dados.get("usage")
        uso = uso if isinstance(uso, dict) else {}
        if self.ao_gastar:
            self.ao_gastar(custo_informado(uso), MODELO)
        return ler_vetor(dados, self.dimensions), uso or None

    def get_embedding_and_usage(self, text: str) -> Embutido:
        try:
            return self.embutir(text)
        except ErroModelo as falha:
            if self.ao_falhar:
                self.ao_falhar(falha)
            raise EmbeddingError(str(falha), model_id=MODELO, provider=PROVEDOR) from falha

    def get_embedding(self, text: str) -> list[float]:
        return self.get_embedding_and_usage(text)[0]

    async def async_get_embedding_and_usage(self, text: str) -> Embutido:
        return await asyncio.to_thread(self.get_embedding_and_usage, text)

    async def async_get_embedding(self, text: str) -> list[float]:
        return (await self.async_get_embedding_and_usage(text))[0]


def montar_base(engine: Engine, embedder: EmbedderOpenRouter) -> Knowledge:
    vetores = PgVector(
        table_name=TABELA_DE_VETORES,
        schema=ESQUEMA,
        db_engine=engine,
        embedder=embedder,
        search_type=SearchType.hybrid,
        content_language=IDIOMA,
    )
    conteudos = PostgresDb(db_engine=engine, db_schema=ESQUEMA, knowledge_table=TABELA_DE_CONTEUDOS)
    return Knowledge(name=NOME, vector_db=vetores, content_db=conteudos)
