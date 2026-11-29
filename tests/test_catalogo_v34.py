import pytest

from athena.sensor.catalogo import DIR_CATALOGO, VERSAO_CATALOGO, ler_lista, ler_perguntas

PASTA = DIR_CATALOGO / VERSAO_CATALOGO
PERGUNTAS = ler_perguntas(PASTA)
POR_ARQUIVO = {
    "bloco_a_1_sinais.yaml": ["A2", "A3", "A4", "A5", "A6", "A7", "A9", "A10", "A11"],
    "bloco_c_5_encerramento.yaml": ["C5", "C13"],
}


@pytest.mark.parametrize(("nome", "esperados"), POR_ARQUIVO.items())
def test_cada_arquivo_tem_as_perguntas_esperadas(nome, esperados):
    codigos = [item["codigo"] for item in ler_lista(PASTA / nome, "perguntas")]

    assert codigos == esperados
    assert set(codigos) <= set(PERGUNTAS)


def test_nenhuma_pergunta_entra_certificada():
    assert {p.status for p in PERGUNTAS.values()} == {"em_certificacao"}
