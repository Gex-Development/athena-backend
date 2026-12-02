import json
import os

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from athena.agentes.medidor import medido
from athena.eventos.medicao import Medicao, Passo
from athena.sensor.consulta import Sensor
from athena.sensor.estado import Msg, montar
from athena.sensor.memoria import Memoria
from tests.jev_falso import CATALOGO, JevFalso, escolha

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
CONFIG = Config("alembic.ini")
CONFIG.set_main_option("sqlalchemy.url", URL_TESTE or "")
GUARDAR_LINHA = (
    "INSERT INTO athena.leituras_do_sensor (chave, marca) "
    "VALUES (repeat('a', 64), CAST(:marca AS jsonb))"
)
ESTADO = montar([Msg("cliente", "t", "quero meu dinheiro de volta \ud83d")], 0, "email")


@pytest.fixture
def motor():
    command.upgrade(CONFIG, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.leituras_do_sensor"))
    yield motor
    motor.dispose()


def sensor(jev, motor):
    cliente = httpx.Client(transport=httpx.MockTransport(jev.responder))
    return Sensor(CATALOGO, dict, "chave", cliente, Memoria(motor))


def perguntar(sensor, conversa=7, estado=ESTADO):
    return sensor.abrir(conversa, estado).perguntar("C1")


def test_a_mesma_entrada_sai_sempre_com_a_mesma_leitura(motor):
    jev = JevFalso(escolha("Saúde"), escolha("Saúde", 0.4))
    primeira = perguntar(sensor(jev, motor))
    segunda = perguntar(sensor(jev, motor), conversa=8)

    assert (primeira.opcao, primeira.confianca, primeira.custo_usd) == ("Saúde", "alta", 0.01)
    assert (segunda.opcao, segunda.confianca, segunda.custo_usd) == ("Saúde", "alta", 0.0)
    assert len(jev.pedidos) == 1


def test_entrada_diferente_e_lida_de_novo(motor):
    jev = JevFalso(escolha("Saúde"), escolha("Saúde", 0.4))
    outro = montar([Msg("cliente", "t", "onde está meu pedido")], 0, "email")

    perguntar(sensor(jev, motor))
    assert perguntar(sensor(jev, motor), estado=outro).confianca == "indefinido"
    assert len(jev.pedidos) == 2


def test_leitura_descartada_nao_fica_guardada(motor):
    jev = JevFalso(None, escolha("Saúde"))

    assert perguntar(sensor(jev, motor)).opcao is None
    assert perguntar(sensor(jev, motor)).opcao == "Saúde"


def test_banco_fora_nao_derruba_a_leitura():
    jev = JevFalso(escolha("Saúde"))
    fora = create_engine("postgresql+psycopg://x:y@127.0.0.1:1/nada_teste?connect_timeout=1")

    assert perguntar(sensor(jev, fora)).opcao == "Saúde"


def test_leitura_da_memoria_nao_conta_como_chamada_de_ia(motor):
    jev = JevFalso(escolha("Saúde"))
    perguntar(sensor(jev, motor))
    medicao = Medicao(passo=Passo.CLASSIFICACAO, versao_catalogo=CATALOGO.versao, conversa_id=8)

    assert perguntar(medido(sensor(jev, motor), medicao), conversa=8).opcao == "Saúde"
    assert (medicao.chamadas_ia, len(jev.pedidos)) == (0, 1)


def test_linha_guardada_incompativel_e_trocada_pela_leitura_nova(motor):
    jev = JevFalso(escolha("Saúde"), escolha("Saúde"), escolha("Saúde", 0.4))
    perguntar(sensor(jev, motor))
    with motor.begin() as conexao:
        conexao.execute(
            text("UPDATE athena.leituras_do_sensor SET marca = marca || '{\"velho\": 1}'")
        )

    assert perguntar(sensor(jev, motor)).opcao == "Saúde"
    assert perguntar(sensor(jev, motor)).confianca == "alta"
    assert len(jev.pedidos) == 2


def test_linha_incompativel_so_apaga_a_que_foi_lida(motor):
    chave, velha = "a" * 64, {"velho": 1}
    nova = {"pergunta": "C1", "tipo": "choice", "resposta": "Saúde"}
    with motor.begin() as conexao:
        conexao.execute(text(GUARDAR_LINHA), {"marca": json.dumps(nova)})
    Memoria(motor).apagar(chave, velha)

    assert Memoria(motor).lembrar(chave).resposta == "Saúde"
