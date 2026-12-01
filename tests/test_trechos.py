from athena.conteudo.trechos import faixas_com, ocorrencias, termos_da_busca


def test_termos_da_busca_sem_acento_sem_vazias_e_sem_repetir():
    termos = termos_da_busca("Prazo de reembolso, (GlucoFit) prazo é 5")

    assert termos == ["prazo", "reembolso", "glucofit", "5"]
    assert termos_da_busca("de o") == ["de", "o"]
    assert len(termos_da_busca(" ".join(f"t{n}" for n in range(20)))) == 12


def test_ocorrencias_contam_os_termos_e_as_repeticoes():
    assert ocorrencias("Prazo, PRAZO e garantia", ["prazo", "garantia", "x"]) == (2, 3)
    assert ocorrencias("prazo " * 60, ["prazo"]) == (1, 50)


def test_primeira_ocorrencia_de_cada_termo_entra_antes_das_repeticoes():
    texto = "garantia".ljust(100) * 27 + "x" * 5_000 + "Reembolso" + "y" * 5_000
    faixas = faixas_com(texto, ["garantia", "reembolso"], 3_400)

    assert faixas == [(0, 1_800), (7_400, 8_600)]


def test_faixas_vizinhas_se_juntam_e_as_que_nao_cabem_ficam_de_fora():
    texto = "a" * 1_000 + "prazo" + "b" * 1_000 + "prazo" + "c" * 5_000 + "prazo"

    assert faixas_com(texto, ["prazo"], 2_500) == [(700, 2_905)]
    assert faixas_com(texto, ["prazo"], 500) == [(700, 1_200)]
    assert faixas_com(texto, ["prazo"], 10) == [(700, 900)]
