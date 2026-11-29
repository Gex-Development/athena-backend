import os
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, wait

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import OperationalError

from athena.identificacao.identificar import Identificacao, PedidoIdentificado
from athena.identificacao.repositorio import (
    PedidoGravado,
    PedidosRecusados,
    gravar_pedidos,
    pedidos_da_conversa,
)
from tests.lake_falso import grupo

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
CONFIG = Config("alembic.ini")
CONFIG.set_main_option("sqlalchemy.url", URL_TESTE or "")

pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")


@pytest.fixture
def motor():
    command.upgrade(CONFIG, "head")
    motor = create_engine(URL_TESTE)
    executar(motor, "TRUNCATE athena.pedidos_conversa")
    yield motor
    motor.dispose()


def executar(motor, comando):
    with motor.begin() as conexao:
        conexao.execute(text("SET LOCAL lock_timeout = '5s'"))
        return conexao.execute(text(comando)).rowcount


def identificacao(*ids, como="contato", regra="citado", fora=False, prob=None, gateway="buygoods"):
    grupos = [grupo(i, "ana@exemplo.com").model_copy(update={"gateway": gateway}) for i in ids]
    pedidos = tuple(PedidoIdentificado(g, como, regra, fora, prob) for g in grupos)
    return Identificacao("encontrado", pedidos)


def gravados(motor, conversa=10):
    return [(p.id_grupo, p.como_achou) for p in pedidos_da_conversa(motor, conversa)]


def test_migration_sobe_sem_dado_pessoal_desce_e_sobe_sem_mexer_nas_outras_tabelas(motor):
    def tabelas():
        return set(inspect(motor).get_table_names(schema="athena"))

    command.downgrade(CONFIG, "0007")
    com_pedidos = tabelas()
    command.downgrade(CONFIG, "0006")
    assert com_pedidos - tabelas() == {"pedidos_conversa"}
    command.upgrade(CONFIG, "0007")
    assert tabelas() == com_pedidos
    colunas = [c["name"] for c in inspect(motor).get_columns("pedidos_conversa", schema="athena")]
    campos = ["gateway", "id_grupo", "como_achou", "regra", "prob_vinculo", "fora_da_garantia"]
    assert colunas == ["conversa_id", *campos, "gravado_em"]


def test_grava_e_le_todos_os_campos_em_ordem_por_conversa(motor):
    gravar_pedidos(motor, 10, identificacao("BB2", "AA1", como="ia", fora=True, prob=0.75))
    gravar_pedidos(motor, 2**40, identificacao("CC3"))
    esperados = [PedidoGravado("buygoods", i, "ia", "citado", 0.75, True) for i in ("AA1", "BB2")]
    assert pedidos_da_conversa(motor, 10) == esperados
    assert "AA1" not in repr(esperados)
    assert gravados(motor, 2**40) == [("CC3", "contato")]
    assert gravados(motor, 12) == []


def test_pedido_achado_por_outra_conversa_e_gravado(motor):
    gravar_pedidos(motor, 10, identificacao("A1", como="outra_conversa"))
    assert gravados(motor) == [("A1", "outra_conversa")]


def test_probabilidade_desconhecida_nao_vira_zero(motor):
    for prob in (None, 0.0, 1.0):
        gravar_pedidos(motor, 10, identificacao("A1", prob=prob))
        assert pedidos_da_conversa(motor, 10)[0].prob_vinculo == prob


def test_gravar_de_novo_apaga_o_que_saiu_atualiza_o_que_continua_e_nao_repete(motor):
    gravar_pedidos(motor, 10, identificacao("A1", "A2"))
    executar(motor, "UPDATE athena.pedidos_conversa SET gravado_em = '2020-01-01'")
    novos = identificacao("A2", "A3", "A3", como="ia", regra="recente", fora=True, prob=0.5)
    gravar_pedidos(motor, 10, novos)
    esperados = [PedidoGravado("buygoods", i, "ia", "recente", 0.5, True) for i in ("A2", "A3")]
    assert pedidos_da_conversa(motor, 10) == esperados
    assert executar(motor, "DELETE FROM athena.pedidos_conversa WHERE gravado_em > '2021-1-1'") == 2


def test_regravar_uma_conversa_nao_mexe_no_mesmo_pedido_das_outras(motor):
    gravar_pedidos(motor, 10, identificacao("A1", "A2"))
    gravar_pedidos(motor, 11, identificacao("A1", "A2"))
    gravar_pedidos(motor, 10, identificacao("A2"))
    gravar_pedidos(motor, 10, Identificacao("ambiguo"))
    assert gravados(motor) == []
    assert gravados(motor, 11) == [("A1", "contato"), ("A2", "contato")]


def test_mesmo_codigo_em_dois_gateways_sao_dois_pedidos(motor):
    dois = (*identificacao("A1").pedidos, *identificacao("A1", gateway="outro").pedidos)
    gravar_pedidos(motor, 10, Identificacao("encontrado", dois))
    assert [p.gateway for p in pedidos_da_conversa(motor, 10)] == ["buygoods", "outro"]
    gravar_pedidos(motor, 10, identificacao("A1"))
    assert [p.gateway for p in pedidos_da_conversa(motor, 10)] == ["buygoods"]


def test_correcao_feita_no_meio_da_gravacao_nao_e_apagada_nem_sobrescrita(motor):
    gravar_pedidos(motor, 10, identificacao("A1", "A2"))
    corrigir = "UPDATE athena.pedidos_conversa SET como_achou = 'corrigido' WHERE id_grupo = 'A1'"
    corrigidas = []

    @event.listens_for(motor, "before_cursor_execute")
    def corrigir_antes_do_insert(_conexao, _cursor, comando, *_):
        if comando.startswith("INSERT"):
            corrigidas.append(executar(motor, corrigir))

    gravar_pedidos(motor, 10, identificacao("A1", "A3"))
    assert corrigidas == [1]
    assert gravados(motor) == [("A1", "corrigido"), ("A3", "contato")]
    gravar_pedidos(motor, 10, identificacao("A3"))
    assert gravados(motor) == [("A1", "corrigido"), ("A3", "contato")]
    gravar_pedidos(motor, 10, Identificacao("sem_chave"))
    assert gravados(motor) == [("A1", "corrigido")]


def test_banco_fora_do_ar_sobe_como_veio():
    fora = create_engine("postgresql+psycopg://127.0.0.1:1/fora?connect_timeout=2")
    with pytest.raises(OperationalError):
        gravar_pedidos(fora, 10, identificacao("A1"))


@pytest.mark.parametrize(
    ("conversa", "ids", "campos", "motivo"),
    [
        (10, ("SEGREDO1",), {"como": "chute"}, "pedidos_conversa_como_achou"),
        (10, ("SEGREDO1",), {"prob": float("nan")}, "pedidos_conversa_prob"),
        (10, ("SEGREDO1",), {"prob": 1.5}, "pedidos_conversa_prob"),
        (10, ("SEGREDO1",), {"prob": -0.1}, "pedidos_conversa_prob"),
        (10, ("SEGREDO1", " \t\n"), {}, "pedidos_conversa_preenchido"),
        (10, ("SEGREDO1",), {"gateway": "\t\n"}, "pedidos_conversa_preenchido"),
        (10, ("SEGREDO1",), {"regra": "\t\n"}, "pedidos_conversa_preenchido"),
        (10, ("SEGREDO1",), {"fora": None}, "NotNullViolation"),
        (10, ("SEGREDO1", "SEGREDO1\0"), {}, "DataError"),
        (10, ("SEGREDO1", "SEGREDO1\ud800"), {}, "UnicodeEncodeError"),
        (0, ("SEGREDO1",), {}, "pedidos_conversa_id_positivo"),
        (-1, ("SEGREDO1",), {}, "pedidos_conversa_id_positivo"),
        (2**63, ("SEGREDO1",), {}, "NumericValueOutOfRange"),
    ],
)
def test_recusado_mantem_o_que_havia_e_nao_mostra_o_codigo(motor, conversa, ids, campos, motivo):
    gravar_pedidos(motor, 10, identificacao("A1"))

    with pytest.raises(PedidosRecusados, match=motivo) as erro:
        gravar_pedidos(motor, conversa, identificacao(*ids, **campos))
    assert "SEGREDO1" not in "".join(traceback.format_exception(erro.value))
    assert gravados(motor) == [("A1", "contato")]


def test_duas_gravacoes_da_mesma_conversa_nao_se_misturam_e_outra_conversa_nao_espera(motor):
    parou, seguir = threading.Event(), threading.Event()

    @event.listens_for(motor, "before_cursor_execute")
    def parar_antes_do_primeiro_insert(_conexao, _cursor, comando, *_):
        if comando.startswith("INSERT") and not parou.is_set():
            parou.set()
            seguir.wait(30)

    with ThreadPoolExecutor() as tarefas:
        try:
            primeira = tarefas.submit(gravar_pedidos, motor, 10, identificacao("A1"))
            assert parou.wait(30)
            segunda = tarefas.submit(gravar_pedidos, motor, 10, identificacao("B1"))
            tarefas.submit(gravar_pedidos, motor, 11, identificacao("C1")).result(timeout=20)
            assert not wait([segunda], timeout=1).done
        finally:
            seguir.set()
        primeira.result(timeout=30)
        segunda.result(timeout=30)
    assert gravados(motor) == [("B1", "contato")]
    assert gravados(motor, 11) == [("C1", "contato")]
