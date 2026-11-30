import os

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from athena.redator.configuracao import (
    CHAVE,
    ConfiguracaoRedator,
    RedatorIndisponivel,
    ler_configuracao_do_redator,
)
from tests.configuracao_falsa import EngineFalsa

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
REVISAO = "0011"
SEGREDO = "segredo-no-valor"
CERTA = {
    "modelo": "autor/modelo",
    "esforco": "minimal",
    "temperatura": 0.4,
    "max_tokens": 3000,
    "ligado": True,
}
SEMEADA = CERTA | {"modelo": "anthropic/claude-sonnet-5.5"}
TODOS = "esforco, ligado, max_tokens, modelo, temperatura"
TROCAR = (
    "UPDATE athena.configuracao SET alterado_por = :autor, "
    "valor = jsonb_set(valor, '{modelo}', to_jsonb('autor/novo'::text)) WHERE chave = 'redator'"
)


def engine_com(valor):
    engine = EngineFalsa()
    engine.valores[CHAVE] = valor
    return engine


@pytest.mark.parametrize(
    "troca",
    [
        {},
        {"esforco": None},
        {"esforco": "high", "temperatura": 0, "max_tokens": 500},
        {"temperatura": 2, "max_tokens": 8000},
    ],
)
def test_le_o_modelo_do_banco(troca):
    valor = CERTA | troca

    assert ler_configuracao_do_redator(engine_com(valor)).model_dump() == valor


@pytest.mark.parametrize(
    ("valor", "campos"),
    [
        (None, "formato geral"),
        ({}, TODOS),
        (CERTA | {"modelo": " "}, "modelo"),
        (CERTA | {"temperatura": 2.1}, "temperatura"),
        (CERTA | {"temperatura": -0.1}, "temperatura"),
        (CERTA | {"temperatura": "0.4"}, "temperatura"),
        (CERTA | {"max_tokens": 499}, "max_tokens"),
        (CERTA | {"max_tokens": 8001}, "max_tokens"),
        (CERTA | {"ligado": "sim"}, "ligado"),
        (CERTA | {"esforco": SEGREDO}, "esforco"),
        (CERTA | {SEGREDO: SEGREDO}, "campo desconhecido"),
    ],
)
def test_configuracao_invalida_diz_o_campo_sem_mostrar_o_valor(valor, campos):
    with pytest.raises(RedatorIndisponivel) as falha:
        ler_configuracao_do_redator(engine_com(valor))

    assert str(falha.value) == f"configuração inválida: redator: valor inválido em {campos}"
    assert falha.value.__suppress_context__ and falha.value.__cause__ is None


@pytest.mark.parametrize(
    ("engine", "mensagem"),
    [
        (EngineFalsa(), "o modelo do redator não está configurado"),
        (engine_com(CERTA | {"ligado": False}), "o redator está desligado na configuração"),
    ],
)
def test_sem_configuracao_ou_desligado_o_redator_nao_usa_outro_modelo(engine, mensagem):
    with pytest.raises(RedatorIndisponivel, match=f"^{mensagem}$"):
        ler_configuracao_do_redator(engine)


@pytest.mark.parametrize("falta", sorted(CERTA))
def test_nenhum_campo_tem_valor_escondido_no_codigo(falta):
    with pytest.raises(ValidationError):
        ConfiguracaoRedator(**{chave: valor for chave, valor in CERTA.items() if chave != falta})


def test_erro_de_validacao_nao_mostra_o_valor():
    with pytest.raises(ValidationError) as falha:
        ConfiguracaoRedator(**CERTA | {"esforco": SEGREDO})

    assert SEGREDO not in str(falha.value)


@pytest.fixture
def banco():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    anterior = ScriptDirectory.from_config(config).get_revision(REVISAO).down_revision
    motor = create_engine(URL_TESTE)

    def descer_e_subir():
        command.downgrade(config, anterior)
        command.upgrade(config, "head")

    def executar(comando, **valores):
        with motor.begin() as conexao:
            conexao.execute(text(comando), valores)

    def zerar():
        command.upgrade(config, "head")
        executar("DELETE FROM athena.configuracao WHERE chave = 'redator'")
        descer_e_subir()

    zerar()
    yield motor, executar, descer_e_subir
    zerar()
    motor.dispose()


@pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
def test_migration_semeia_o_modelo_e_a_troca_no_banco_vale_na_leitura_seguinte(banco):
    motor, executar, _ = banco
    assert ler_configuracao_do_redator(motor).model_dump() == SEMEADA

    executar(TROCAR, autor=None)

    assert ler_configuracao_do_redator(motor).modelo == "autor/novo"


@pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
@pytest.mark.parametrize(("autor", "modelo"), [("ana", "autor/novo"), (None, SEMEADA["modelo"])])
def test_descer_e_subir_preserva_so_a_escolha_com_autor(banco, autor, modelo):
    motor, executar, descer_e_subir = banco
    executar(TROCAR, autor=autor)

    descer_e_subir()

    assert ler_configuracao_do_redator(motor).modelo == modelo
