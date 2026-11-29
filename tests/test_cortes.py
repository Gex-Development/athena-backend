import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from athena.sensor.cortes import certificados

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")

INSERIR = text(
    "INSERT INTO athena.cortes (pergunta, alto, baixo, alterado_em) "
    "VALUES ('C1', :alto, :baixo, '2020-01-01')"
)


@pytest.fixture
def motor():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.cortes"))
    yield motor
    motor.dispose()


def test_corte_guarda_a_pergunta_e_atualiza_a_data_da_mudanca(motor):
    with motor.begin() as conexao:
        conexao.execute(INSERIR, {"alto": "0.85", "baixo": "0.6"})
    with motor.begin() as conexao:
        conexao.execute(text("UPDATE athena.cortes SET alto = 0.9 WHERE pergunta = 'C1'"))
        linha = conexao.execute(
            text(
                "SELECT alto, baixo, certificada_em, alterado_em > now() - interval '1 minute' "
                "AS recente FROM athena.cortes"
            )
        ).one()

    assert (str(linha.alto), str(linha.baixo)) == ("0.9", "0.6")
    assert linha.certificada_em is None
    assert linha.recente


@pytest.mark.parametrize(
    ("alto", "baixo"),
    [
        ("0.5", "0.6"),
        ("0.5001", "0.5004"),
        ("1.1", "0.5"),
        ("1.0004", "0.5"),
        ("0.5", "-0.1"),
        ("0.5", "-0.0004"),
        ("NaN", "0.5"),
    ],
)
def test_corte_fora_de_ordem_ou_de_zero_a_um_e_recusado(motor, alto, baixo):
    with pytest.raises(IntegrityError, match="cortes_em_ordem"), motor.begin() as conexao:
        conexao.execute(INSERIR, {"alto": alto, "baixo": baixo})


@pytest.mark.parametrize("fuso", ["Pacific/Kiritimati", "Etc/GMT+12"])
def test_so_o_corte_certificado_ate_hoje_vale(motor, fuso):
    hoje = datetime.now(UTC).date()
    with motor.begin() as conexao:
        conexao.execute(
            text(
                "INSERT INTO athena.cortes (pergunta, alto, baixo, certificada_em) VALUES "
                "('C1', 0.9, 0.7, :hoje), ('C5', 0.9, 0.7, NULL), "
                "('A4', 0.9, 0.7, :amanha), ('A5', 1, 1, '2026-01-01')"
            ),
            {"hoje": hoje, "amanha": hoje + timedelta(days=1)},
        )
    em_outro_fuso = create_engine(URL_TESTE, connect_args={"options": f"-c timezone={fuso}"})

    lidos = certificados(em_outro_fuso)

    em_outro_fuso.dispose()
    assert set(lidos) == {"C1", "A5"}
    assert (lidos["C1"].alto, lidos["C1"].baixo) == (0.9, 0.7)
    assert lidos["A5"].baixo < lidos["A5"].alto < 1
