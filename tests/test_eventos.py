import json
import os
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from athena.eventos.registro import (
    TipoEvento,
    apagar_antigos,
    listar,
    preparar,
    registrar,
)
from tests.test_contrato import carregar

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
precisa_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")


def aninhado(niveis):
    dados = 1
    for nivel in range(niveis):
        dados = {"dentro": dados} if nivel % 2 else [dados]
    return {"fora": dados}


@pytest.mark.parametrize(
    "dados",
    [
        {"texto": "quero cancelar"},
        {"pedido": {"email": "x"}},
        {"contato": "maria@gexcorp.com.br"},
        {"origem": "+1 (305) 555-0199"},
        {"lista": ["ok", "joao@gmail.com"]},
        {"lista": ["quero cancelar"]},
        {"outra": "typesafe/jev-1.13-20260917"},
        aninhado(20),
    ]
    + [{chave: 1} for chave in ("Maria Silva", "ana@exemplo.com")]
    + [{"customerPhone": valor} for valor in (32221234.0, 1.5, -1, 10000, [1])]
    + [{"numero": valor} for valor in (10**9, -(10**9), -13055550199.0)]
    + [{"motivo": valor} for valor in ("c" * 121, "a\u200bb", "nulo\x00", "\ud800")]
    + [{"motivo": valor} for valor in ("ana\uff20a.com", "ana@a\uff0ecom", "ana@a\uff61com")]
    + [{"motivo": f"11{traco}99999{traco}8888"} for traco in "\u2013\u2011\u2212_/,"]
    + [{"modelo": valor} for valor in ("openai/1305555019", "ana@exemplo.com/x")]
    + [{"modelo": f"openai/a-305-555-0199{data}"} for data in ("", "-20260917")]
    + [{"modelo": "openai/" + "a" * 113 + "-20260917:" + "b" * 20}],
)
def test_evento_recusa_texto_e_dado_pessoal_sem_repetir_o_valor(dados):
    with pytest.raises(ValueError) as falha:
        preparar(dados)

    assert str(falha.value) == "evento não guarda texto nem dado pessoal"


@pytest.mark.parametrize(
    "dados",
    [
        {"lista": {"joao@exemplo.com"}},
        {"joao@exemplo.com": datetime(2026, 11, 28, tzinfo=UTC)},
        {"falha": RuntimeError("quero cancelar")},
        {"custo": float("nan")},
        {"custo": Decimal("NaN")},
        {"custo": Decimal("sNaN")},
        {("a", "b"): 1},
        {"numero": 10**5000},
        ["ok"],
        "cancelar",
        0,
    ],
)
def test_evento_recusa_formato_sem_repetir_o_valor(dados):
    with pytest.raises(ValueError) as falha:
        preparar(dados)

    assert str(falha.value) == "evento só guarda objeto com número, código, lista e objeto"
    assert not getattr(falha.value, "__notes__", [])


def test_evento_confere_tupla_e_versao_e_exige_conversa():
    with pytest.raises(ValueError, match="nem dado pessoal"):
        preparar({"lista": ("ok", "joao@exemplo.com")})
    with pytest.raises(ValueError, match="nem dado pessoal"):
        registrar(None, 1, TipoEvento.PASSO, versao_catalogo="quero cancelar")
    with pytest.raises(ValueError, match="sem conversa"):
        registrar(None, None, TipoEvento.RECEBIDA)


@pytest.mark.parametrize(
    "chave",
    ["text", "message", "customerName", "name", "address", "content", "subject", "body"]
    + ["assunto", "resumo", "CPF", "telefoneFixo", "fone", "whats-app", "textoCliente", "e-mail"]
    + ["customer_email", "ultimaMensagem", "Conteúdo", "endereço", "sobrenome", "ｔｅｘｔｏ"]
    + ["numeroWhatsApp", "contato_whats_app", "lista_CPFs", "pedido_NOMEs", "meu_cPF"],
)
def test_evento_recusa_chave_de_texto_ou_de_pessoa(chave):
    with pytest.raises(ValueError, match="nem dado pessoal"):
        preparar({"dados": [{chave: "Maria"}]})


def test_evento_aceita_modelo_contagem_e_decimal():
    dados = {
        "modelo": "typesafe/jev-1.13-20260917",
        "mensagens": 9999,
        "emailEnviado": True,
        "contato": 999999999,
        "motivo": "c" * 111 + "123456789",
        "fundo": aninhado(18),
        "nome": None,
        "reserva": {"modelo": "openai/gpt-5.4-mini-2026-03-17:nitro"},
        "outros": [{"modelo": m} for m in ("gpt-4o-2024-08-06", "Meta/GPT_5-20260101")],
    }

    assert json.loads(preparar(dados)) == dados
    assert preparar({"custoUsd": Decimal("0.00019800000")}) == '{"custoUsd": 0.000198}'
    assert preparar(None) == "{}"


def test_enum_do_contrato_e_o_mesmo_do_codigo():
    schemas = carregar("componentes.yaml")["components"]["schemas"]

    assert set(schemas["TipoEvento"]["enum"]) == {tipo.value for tipo in TipoEvento}


def test_evento_aceita_codigos_e_numeros():
    preparar({"motivo": "cancelamento", "confianca": 0.93, "pedido": "A2KZ8KVJ"})


@pytest.fixture
def engine():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.eventos"))
    yield motor
    motor.dispose()


@precisa_banco
def test_registra_e_lista_a_trilha_da_conversa(engine):
    registrar(engine, 77, TipoEvento.RECEBIDA, duracao_ms=12)
    registrar(
        engine, 77, TipoEvento.CLASSIFICADA, versao_catalogo="v3.4", dados={"motivo": "rastreio"}
    )
    registrar(engine, 99, TipoEvento.RECEBIDA)

    trilha = listar(engine, conversa_id=77)

    assert [e.tipo for e in trilha] == [TipoEvento.CLASSIFICADA, TipoEvento.RECEBIDA]
    assert trilha[0].versaoCatalogo == "v3.4"
    assert trilha[0].dados == {"motivo": "rastreio"}
    assert trilha[1].duracaoMs == 12
    assert listar(engine, tipo=TipoEvento.RECEBIDA, antes_de_id=int(trilha[1].id)) == []


@precisa_banco
def test_com_a_conexao_quem_chama_decide_quando_confirmar(engine):
    with engine.connect() as conexao:
        registrar(conexao, 78, TipoEvento.RECEBIDA)
        assert conexao.in_transaction()
        conexao.rollback()
        registrar(conexao, 79, TipoEvento.RECEBIDA)
        conexao.commit()

    assert [e.conversaId for e in listar(engine)] == [79]


@precisa_banco
def test_banco_recusa_tipo_fora_do_contrato(engine):
    with pytest.raises(Exception, match="eventos_tipo_valido"), engine.begin() as conexao:
        conexao.execute(text("INSERT INTO athena.eventos (conversa_id, tipo) VALUES (1, 'outro')"))


@precisa_banco
@pytest.mark.parametrize(
    "tipo", [TipoEvento.CONTROLE_ALTERADO, TipoEvento.PASSO, TipoEvento.FALHOU]
)
def test_evento_global_grava_sem_conversa(engine, tipo):
    registrar(engine, None, tipo)

    assert [(e.conversaId, e.tipo) for e in listar(engine)] == [(None, tipo)]


@precisa_banco
def test_banco_recusa_decisao_sem_conversa(engine):
    with (
        pytest.raises(IntegrityError, match="eventos_conversa_ou_global"),
        engine.begin() as conexao,
    ):
        conexao.execute(text("INSERT INTO athena.eventos (tipo) VALUES ('recebida')"))


@precisa_banco
def test_migration_desce_e_sobe_com_eventos_novos_no_banco(engine):
    registrar(engine, None, TipoEvento.CONTROLE_ALTERADO)
    registrar(engine, None, TipoEvento.PASSO)
    registrar(engine, 7, TipoEvento.FALHOU)
    registrar(engine, 7, TipoEvento.RECEBIDA)
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)

    command.downgrade(config, "0005")
    command.upgrade(config, "head")

    assert [e.tipo for e in listar(engine)] == [TipoEvento.RECEBIDA]


@precisa_banco
def test_retencao_apaga_so_os_antigos(engine):
    registrar(engine, 5, TipoEvento.RECEBIDA)
    with engine.begin() as conexao:
        conexao.execute(
            text(
                "INSERT INTO athena.eventos (conversa_id, tipo, em_utc) "
                "VALUES (5, 'enviada', now() - interval '200 days')"
            )
        )

    assert apagar_antigos(engine, 180) == 1
    assert len(listar(engine, conversa_id=5)) == 1
