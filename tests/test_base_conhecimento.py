import json
import os

import httpx
import pytest
from agno.exceptions import EmbeddingError
from agno.knowledge.reader.text_reader import TextReader
from sqlalchemy import create_engine, inspect, text

from athena.conhecimento.base import (
    DIMENSOES,
    LIMITE_SEGUNDOS,
    MODELO,
    TABELA_DE_CONTEUDOS,
    TABELA_DE_VETORES,
    EmbedderOpenRouter,
    montar_base,
)
from athena.ia.openrouter import PROVEDOR_ZDR, ErroFormato, ErroModelo

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
precisa_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
CUSTO = 0.00002041
REGRA = "Chargeback tem prioridade máxima."


class Falso:
    def __init__(self, dimensoes=DIMENSOES, status=200):
        self.dimensoes, self.status = dimensoes, status
        self.corpos, self.gastos, self.esperas = [], [], []
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        assert pedido.url.path == "/api/v1/embeddings"
        assert pedido.headers["authorization"] == "Bearer chave-inventada"
        self.corpos.append(json.loads(pedido.content))
        self.esperas.append(pedido.extensions["timeout"]["read"])
        dados = [{"embedding": [1.0] * self.dimensoes, "index": 0}] if self.dimensoes else []
        return httpx.Response(self.status, json={"data": dados, "usage": {"cost": CUSTO}})

    def embedder(self, **campos):
        ligacao = {"chave": " chave-inventada\n", "cliente": self.http}
        return EmbedderOpenRouter(
            ao_gastar=lambda custo, modelo: self.gastos.append((custo, modelo)),
            **(ligacao | campos),
        )


def test_embedding_exige_zdr_e_prazo_pede_as_dimensoes_da_base_e_informa_o_custo():
    falso = Falso()

    vetor, uso = falso.embedder().get_embedding_and_usage(REGRA)

    [corpo] = falso.corpos
    assert corpo["provider"] == PROVEDOR_ZDR
    assert (corpo["model"], corpo["dimensions"], corpo["input"]) == (MODELO, DIMENSOES, REGRA)
    assert len(vetor) == DIMENSOES
    assert uso == {"cost": CUSTO}
    assert falso.gastos == [(CUSTO, MODELO)]
    assert 0 < falso.esperas[0] <= LIMITE_SEGUNDOS


@pytest.mark.parametrize(
    ("dimensoes", "motivo"),
    [(DIMENSOES - 1, f"{DIMENSOES - 1} dimensões"), (0, "não trouxe o vetor")],
)
def test_vetor_de_outro_tamanho_ou_ausente_e_recusado_com_o_custo_contado(dimensoes, motivo):
    falso = Falso(dimensoes=dimensoes)

    with pytest.raises(EmbeddingError, match=motivo) as recusa:
        falso.embedder().get_embedding(REGRA)

    assert isinstance(recusa.value.__cause__, ErroFormato)
    assert falso.gastos == [(CUSTO, MODELO)]


@pytest.mark.parametrize(
    ("texto", "campos", "chamadas"),
    [("  ", {}, 0), (REGRA, {"chave": "chave-inválida"}, 0), (REGRA, {"tentativas": 1}, 1)],
)
def test_texto_vazio_chave_invalida_e_falha_do_modelo_dao_erro_sem_custo(texto, campos, chamadas):
    falso = Falso(status=503)

    with pytest.raises(EmbeddingError) as recusa:
        falso.embedder(limite=3, **campos).get_embedding(texto)

    assert isinstance(recusa.value.__cause__, ErroModelo)
    assert (len(falso.corpos), falso.gastos) == (chamadas, [])
    assert all(0 < espera <= 3 for espera in falso.esperas)


@pytest.fixture
def base():
    falso, motor = Falso(), create_engine(URL_TESTE)
    apagar = text(f"DROP TABLE IF EXISTS ai.{TABELA_DE_VETORES}")
    with motor.begin() as conexao:
        conexao.execute(apagar)
    montada = montar_base(motor, falso.embedder())
    assert montada.remove_all_content()
    yield montada, motor
    montada.remove_all_content()
    with motor.begin() as conexao:
        conexao.execute(apagar)
    motor.dispose()


@precisa_banco
def test_base_fica_no_schema_ai_e_a_busca_hibrida_le_portugues(base):
    montada, motor = base
    textos = {"Garantia": "Aceite a devolução em 60 dias.", "SMS": "Escreva em 160 caracteres."}
    for titulo, texto in textos.items():
        montada.insert(name=titulo, text_content=texto, reader=TextReader(chunk=False))

    primeiro, segundo = montada.search("devoluções")

    tabelas = set(inspect(motor).get_table_names(schema="ai"))
    assert {TABELA_DE_VETORES, TABELA_DE_CONTEUDOS} <= tabelas
    assert TABELA_DE_VETORES not in inspect(motor).get_table_names(schema="athena")
    assert (primeiro.name, primeiro.content) == ("Garantia", textos["Garantia"])
    assert primeiro.meta_data["similarity_score"] > segundo.meta_data["similarity_score"]
    assert [conteudo.status for conteudo in montada.get_content()[0]] == ["completed"] * 2
