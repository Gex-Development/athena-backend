from athena.sensor.catalogo import DIR_CATALOGO, VERSAO_CATALOGO, ler_lista, ler_perguntas

PASTA = DIR_CATALOGO / VERSAO_CATALOGO
PERGUNTAS = ler_perguntas(PASTA)
POR_ARQUIVO = {
    "bloco_a_1_sinais.yaml": ["A2", "A3", "A4", "A5", "A6", "A7", "A9", "A10", "A11"],
    "bloco_c_5_encerramento.yaml": ["C5", "C13"],
}


def test_cada_arquivo_tem_as_perguntas_esperadas():
    achadas = {
        arquivo.name: list(ler_lista(arquivo, "perguntas"))
        for arquivo in PASTA.glob("bloco_*.yaml")
    }
    codigos = {nome: [item["codigo"] for item in itens] for nome, itens in achadas.items()}

    assert codigos == POR_ARQUIVO
    assert list(PERGUNTAS) == [c for nome in sorted(POR_ARQUIVO) for c in POR_ARQUIVO[nome]]


def test_nenhuma_pergunta_entra_certificada():
    assert {p.status for p in PERGUNTAS.values()} == {"em_certificacao"}
