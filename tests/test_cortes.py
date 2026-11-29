import os
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from athena.sensor.catalogo import carregar
from athena.sensor.cortes import certificados

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")

CONFIG = Config("alembic.ini")
CONFIG.set_main_option("sqlalchemy.url", URL_TESTE or "")
CATALOGO = carregar().perguntas
CERTIFICAR = text(
    "INSERT INTO athena.cortes "
    "(pergunta, alto, baixo, certificada_em, assinatura, versao_catalogo) "
    "VALUES (:pergunta, :alto, :baixo, :certificada_em, :assinatura, 'v3.4')"
)
INSERIR = text(
    "INSERT INTO athena.cortes (pergunta, alto, baixo, alterado_em) "
    "VALUES ('C1', :alto, :baixo, '2020-01-01')"
)


@pytest.fixture
def motor():
    command.upgrade(CONFIG, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.cortes"))
    yield motor
    motor.dispose()


def certificar(motor, *linhas):
    with motor.begin() as conexao:
        for codigo, alto, baixo, certificada_em in linhas:
            linha = {"pergunta": codigo, "alto": alto, "baixo": baixo}
            extra = {"certificada_em": certificada_em, "assinatura": CATALOGO[codigo].assinatura()}
            conexao.execute(CERTIFICAR, linha | extra)


def executar(motor, comando):
    with motor.begin() as conexao:
        return conexao.execute(text(comando))


def coluna(motor, nome, tabela="cortes"):
    return executar(motor, f"SELECT {nome} FROM athena.{tabela}").scalars().all()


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
    certificar(
        motor,
        ("C1", 0.9, 0.7, hoje),
        ("C5", 0.9, 0.7, None),
        ("A4", 0.9, 0.7, hoje + timedelta(days=1)),
        ("A5", 1, 1, "2026-01-01"),
    )
    em_outro_fuso = create_engine(URL_TESTE, connect_args={"options": f"-c timezone={fuso}"})

    lidos = certificados(em_outro_fuso, CATALOGO)

    em_outro_fuso.dispose()
    assert set(lidos) == {"C1", "A5"}
    assert (lidos["C1"].alto, lidos["C1"].baixo) == (0.9, 0.7)
    assert lidos["A5"].baixo < lidos["A5"].alto < 1


def test_texto_igual_herda_o_corte_e_texto_mudado_volta_a_nao_certificado(motor):
    certificar(motor, ("C1", 0.9, 0.7, "2026-01-01"), ("C5", 0.9, 0.7, "2026-01-01"))
    c1, c5 = CATALOGO["C1"], CATALOGO["C5"]
    mudado = c5.model_copy(update={"instrucao": f"{c5.instrucao} Now."})

    assert set(certificados(motor, {"C1": c1, "C5": c5})) == {"C1", "C5"}
    assert set(certificados(motor, {"C1": c1.model_copy(), "C5": mudado})) == {"C1"}
    assert certificados(motor, {"C1": c5, "C5": c1}) == {}
    assert certificados(motor, {}) == {}


@pytest.mark.parametrize(
    "mudanca", ["alto = 0.91", "baixo = 0.71", "assinatura = 'outra'", "assinatura = NULL"]
)
def test_mudar_o_corte_ou_a_assinatura_limpa_a_certificacao(motor, mudanca):
    certificar(motor, ("C1", 0.9, 0.7, "2026-01-01"), ("C5", 0.9, 0.7, "2026-01-01"))
    executar(
        motor,
        f"UPDATE athena.cortes SET {mudanca}, certificada_em = '2026-02-02' WHERE pergunta = 'C1'",
    )

    assert set(certificados(motor, CATALOGO)) == {"C5"}
    assert coluna(motor, "certificada_em").count(None) == 1


def test_regravar_o_mesmo_corte_ou_so_a_versao_mantem_e_da_para_certificar_depois(motor):
    certificar(motor, ("C1", 0.9, 0.7, "2026-01-01"))
    executar(motor, "UPDATE athena.cortes SET alto = 0.90, versao_catalogo = 'v3.5'")
    assert set(certificados(motor, CATALOGO)) == {"C1"}

    executar(motor, "UPDATE athena.cortes SET alto = 0.95")
    assert certificados(motor, CATALOGO) == {}
    executar(motor, "UPDATE athena.cortes SET certificada_em = '2026-02-02'")
    assert certificados(motor, CATALOGO)["C1"].alto == 0.95


def test_migration_preserva_os_cortes_e_so_volta_a_valer_com_assinatura(motor):
    certificar(motor, ("C1", 0.9, 0.7, "2026-01-01"))
    executar(motor, "TRUNCATE athena.pedidos_conversa")
    executar(
        motor,
        "INSERT INTO athena.pedidos_conversa "
        "(conversa_id, gateway, id_grupo, como_achou, regra, fora_da_garantia) VALUES "
        "(1, 'g', 'A1', 'outra_conversa', 'citado', false), (1, 'g', 'A2', 'ia', 'citado', false)",
    )
    try:
        command.downgrade(CONFIG, "0007")
        nomes = [c["name"] for c in inspect(motor).get_columns("cortes", schema="athena")]
        assert not {"assinatura", "versao_catalogo"} & set(nomes)
        assert coluna(motor, "id_grupo", "pedidos_conversa") == ["A2"]
        with pytest.raises(IntegrityError, match="pedidos_conversa_como_achou"):
            executar(motor, "UPDATE athena.pedidos_conversa SET como_achou = 'outra_conversa'")
        executar(motor, "UPDATE athena.cortes SET alto = 0.95")
        assert None not in coluna(motor, "certificada_em")
    finally:
        command.upgrade(CONFIG, "head")

    executar(motor, "TRUNCATE athena.pedidos_conversa")
    assert coluna(motor, "assinatura") == [None]
    assert certificados(motor, {}) == {}
    assert certificados(motor, CATALOGO) == {}
