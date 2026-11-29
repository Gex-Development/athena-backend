import pytest

from athena.sensor.catalogo import DIR_CATALOGO, VERSAO_CATALOGO, ler_lista, ler_perguntas

PASTA = DIR_CATALOGO / VERSAO_CATALOGO
PERGUNTAS = ler_perguntas(PASTA)
POR_ARQUIVO = {
    "bloco_a_1_sinais.yaml": ["A2", "A3", "A4", "A5", "A6", "A7", "A9", "A10", "A11"],
    "bloco_c_5_encerramento.yaml": ["C5", "C13"],
    "bloco_a_2_motivo.yaml": ["A12", "A13"],
    "bloco_c_1_motivo.yaml": ["C1"],
    "bloco_b_agente.yaml": ["B1", "B2", "B3", "B4", "B8"],
    "bloco_c_2_submotivos.yaml": [
        "C2_arrependimento_motivo_pessoal",
        "C2_cobranca_preco",
        "C2_confianca_fraude",
        "C2_compra_nao_reconhecida",
    ],
}


@pytest.mark.parametrize(("nome", "esperados"), POR_ARQUIVO.items())
def test_cada_arquivo_tem_as_perguntas_esperadas(nome, esperados):
    codigos = [item["codigo"] for item in ler_lista(PASTA / nome, "perguntas")]

    assert codigos == esperados
    assert set(codigos) <= set(PERGUNTAS)


def test_nenhuma_pergunta_entra_certificada():
    assert {p.status for p in PERGUNTAS.values()} == {"em_certificacao"}


def test_c1_e_a12_tem_os_mesmos_motivos():
    c1, a12 = PERGUNTAS["C1"].criterios, dict(PERGUNTAS["A12"].criterios)
    a12.pop("nenhum")

    assert a12 == c1
    assert len(c1) == 15
    assert "outro" in c1


def test_c1_manda_conferir_os_dados_do_pedido():
    assert "order_summary" in PERGUNTAS["C1"].instrucao


def test_b2_tem_opcao_para_mensagem_sem_oferta():
    assert "nenhuma" in PERGUNTAS["B2"].criterios
    assert "answer nenhuma" in PERGUNTAS["B2"].instrucao
