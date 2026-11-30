import dataclasses
import os
from uuid import uuid4

import pytest
from sqlalchemy import text

from athena.fila import (
    concluir,
    devolver,
    recuperar_vencidas,
    reivindicar,
    soltar,
)
from tests.test_fila import CAIXAS, engine, estados, por

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
__all__ = ["engine"]


def mudar(engine, comando):
    with engine.begin() as conexao:
        conexao.execute(text(comando))


def ler(engine, coluna):
    with engine.connect() as conexao:
        return conexao.execute(text(f"SELECT {coluna} FROM athena.fila")).scalar_one()


def espera(engine):
    return round(float(ler(engine, "EXTRACT(EPOCH FROM disponivel_em - alterado_em)")))


def liberar(engine):
    mudar(engine, "UPDATE athena.fila SET disponivel_em = now() WHERE estado = 'pendente'")


def vencer(engine):
    mudar(engine, "UPDATE athena.fila SET posse_ate = now() - interval '1 second'")


def test_falha_volta_com_espera_crescente_e_a_quarta_vira_morta(engine):
    por(engine, 100)
    esperas = []
    for _ in range(3):
        item = reivindicar(engine, CAIXAS)
        assert devolver(engine, item, "redacao", "TimeoutError") == "pendente"
        assert reivindicar(engine, CAIXAS) is None
        esperas.append(espera(engine))
        liberar(engine)

    quarta = reivindicar(engine, CAIXAS)

    assert esperas == [30, 120, 600]
    assert quarta.tentativas == 4
    assert devolver(engine, quarta, "redacao", "TimeoutError") == "morta"
    assert (ler(engine, "falha_passo"), ler(engine, "falha_erro")) == ("redacao", "TimeoutError")
    liberar(engine)
    assert reivindicar(engine, CAIXAS) is None


@pytest.mark.parametrize("erro", ["ana@x.com", "Ana Lima", "Erro\x00", "E" * 81, "", "5511", None])
def test_falha_que_nao_e_so_um_nome_e_recusada_sem_mostrar_o_texto(engine, erro):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)

    for recusada in (
        lambda: devolver(engine, item, "redacao", erro),
        lambda: devolver(engine, item, erro, "TimeoutError"),
        lambda: recuperar_vencidas(engine, "entrada", erro),
    ):
        with pytest.raises(ValueError, match="^O passo e o erro da falha precisam ser só nomes$"):
            recusada()
    assert estados(engine) == ["executando"]


def test_falha_definitiva_morre_na_primeira(engine):
    por(engine, 100)

    assert (
        devolver(engine, reivindicar(engine, CAIXAS), "entrada", "CaixaProibida", definitiva=True)
        == "morta"
    )


def test_morta_nao_prende_a_conversa_e_nao_volta_a_entrar(engine):
    por(engine, 100)
    devolver(engine, reivindicar(engine, CAIXAS), "entrada", "CaixaProibida", definitiva=True)
    por(engine, 101)

    assert por(engine, 100) is None
    assert reivindicar(engine, CAIXAS).mensagem_id == 101


def test_quem_perdeu_a_posse_nao_mexe_no_item(engine):
    por(engine, 100)
    velho = reivindicar(engine, CAIXAS)
    vencer(engine)
    recuperar_vencidas(engine, "entrada", "PosseVencida")
    liberar(engine)
    novo = reivindicar(engine, CAIXAS)

    assert devolver(engine, velho, "redacao", "TimeoutError") is None
    assert not soltar(engine, velho)
    assert not concluir(engine, velho)
    assert estados(engine) == ["executando"]
    assert concluir(engine, novo)


def test_mensagem_nova_espera_a_mais_velha_da_mesma_conversa_que_falhou(engine):
    por(engine, 100)
    por(engine, 101)
    devolver(engine, reivindicar(engine, CAIXAS), "redacao", "TimeoutError")
    por(engine, 200, conversa=8)

    assert reivindicar(engine, CAIXAS).mensagem_id == 200
    assert reivindicar(engine, CAIXAS) is None
    liberar(engine)
    velha = reivindicar(engine, CAIXAS)
    assert velha.mensagem_id == 100
    assert concluir(engine, velha)
    assert reivindicar(engine, CAIXAS).mensagem_id == 101


def test_posse_vencida_volta_com_espera_e_so_ela(engine):
    por(engine, 100)
    por(engine, 200, conversa=8)
    reivindicar(engine, CAIXAS)
    viva = reivindicar(engine, CAIXAS)
    mudar(
        engine,
        "UPDATE athena.fila SET posse_ate = now() - interval '1 second' WHERE mensagem_id = 100",
    )

    assert recuperar_vencidas(engine, "entrada", "PosseVencida") == []
    assert estados(engine) == ["pendente", "executando"]
    assert concluir(engine, viva)


def test_item_que_derruba_o_worker_quatro_vezes_morre(engine):
    por(engine, 100)
    mortas, esperas = [], []
    for _ in range(4):
        reivindicar(engine, CAIXAS)
        vencer(engine)
        mortas += recuperar_vencidas(engine, "entrada", "PosseVencida")
        esperas.append(espera(engine))
        liberar(engine)

    assert [(m.mensagem_id, m.conversa_id, m.tentativas) for m in mortas] == [(100, 7, 4)]
    assert esperas[:3] == [30, 120, 600]
    assert (ler(engine, "falha_passo"), ler(engine, "falha_erro")) == ("entrada", "PosseVencida")
    assert estados(engine) == ["morta"]


def test_soltar_devolve_na_hora_sem_gastar_tentativa(engine):
    por(engine, 100)
    item = reivindicar(engine, CAIXAS)

    assert not soltar(engine, dataclasses.replace(item, posse=uuid4()))
    assert soltar(engine, item)
    assert reivindicar(engine, CAIXAS).tentativas == 1
