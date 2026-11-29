import os

import pytest
from alembic import command
from alembic.config import Config
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

from athena.config.banco import get_engine
from athena.config.cifra import SegredoCifrado, cifrar, decifrar
from athena.config.painel import ConfiguracaoInvalida, gravar_configuracao, ler_configuracao
from tests.configuracao_falsa import EngineFalsa

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
CHAVE_AES = "A" * 43 + "="
SECRETO = "segredo-no-erro"


class Exemplo(BaseModel, extra="forbid"):
    nome: str = "ação"
    peso: float = 0.5
    mapa: dict[str, int] = {}
    fora: str = Field(default="", exclude=True)


def test_le_o_que_gravou_e_chave_que_nao_existe_e_none():
    engine = EngineFalsa()
    assert ler_configuracao(engine, "c", Exemplo) is None

    gravar_configuracao(engine, "c", Exemplo(), "ana")

    assert ler_configuracao(engine, "c", Exemplo) == Exemplo()


@pytest.mark.parametrize(
    ("modelo", "valor", "onde"),
    [
        (Exemplo, None, "formato geral"),
        (Exemplo, [SECRETO], "formato geral"),
        (Exemplo, {"peso": SECRETO, "mapa": {SECRETO: "x"}}, "mapa, peso"),
        (Exemplo, {SECRETO: 1}, "campo desconhecido"),
        (SegredoCifrado, {"versao": 2, "nonce": SECRETO, "dados": SECRETO}, "versao"),
    ],
)
def test_valor_invalido_diz_o_campo_sem_mostrar_o_que_esta_guardado(modelo, valor, onde):
    engine = EngineFalsa()
    engine.valores["c"] = valor

    with pytest.raises(ConfiguracaoInvalida, match=f"^c: valor inválido em {onde}$") as falha:
        ler_configuracao(engine, "c", modelo)

    assert falha.value.__suppress_context__ and falha.value.__cause__ is None


@pytest.mark.parametrize("troca", [{"peso": float("nan")}, {"nome": [SECRETO]}, {"fora": "x"}])
def test_valor_que_nao_volta_igual_nao_e_gravado(troca, recwarn):
    engine = EngineFalsa()

    with pytest.raises(ConfiguracaoInvalida, match="^c: o valor não pode ser gravado$") as falha:
        gravar_configuracao(engine, "c", Exemplo().model_copy(update=troca), "ana")

    assert falha.value.__suppress_context__ and falha.value.__cause__ is None
    assert engine.valores == {} and not recwarn.list


def test_erro_do_banco_nao_mostra_os_parametros():
    assert get_engine().hide_parameters


@pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
def test_no_banco_o_segredo_fica_cifrado_e_gravar_de_novo_troca_o_valor_e_o_autor():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    chave = f"teste.{os.urandom(4).hex()}"

    for texto, autor in (("antigo", "ana"), (SECRETO, "bia")):
        gravar_configuracao(motor, chave, cifrar(CHAVE_AES, chave, texto), autor)
    for alvo, nome in ((chave, SECRETO + "\0"), (None, SECRETO)):
        with pytest.raises(ConfiguracaoInvalida, match=f"^{alvo}: o valor não pode ser gravado$"):
            gravar_configuracao(motor, alvo, Exemplo(nome=nome), "caio")

    lido = ler_configuracao(motor, chave, SegredoCifrado)
    apagar = "DELETE FROM athena.configuracao WHERE chave = :chave RETURNING valor, alterado_por"
    with motor.begin() as conexao:
        guardado, autor = conexao.execute(text(apagar), {"chave": chave}).one()
    motor.dispose()
    assert autor == "bia" and decifrar(CHAVE_AES, chave, lido) == SECRETO
    assert set(guardado) == {"versao", "nonce", "dados"} and SECRETO not in str(guardado)
