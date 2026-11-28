import yaml

from athena.sensor.catalogo import DIR_CATALOGO, VERSAO_CATALOGO, ler_lista

PASTA = DIR_CATALOGO / VERSAO_CATALOGO
SUBMOTIVOS_POR_MOTIVO = {
    "taxonomia_1_motivos.yaml": {
        "cancelamento_sem_motivo": 0,
        "arrependimento": 5,
        "cobranca_preco": 6,
    },
    "taxonomia_2_motivos.yaml": {
        "confianca_fraude": 4,
        "compra_nao_reconhecida": 4,
        "saude": 5,
        "produto_nao_funcionou": 5,
    },
}


def test_cada_arquivo_tem_os_motivos_e_submotivos_esperados():
    achados = {
        arquivo.name: {m["codigo"]: len(m["submotivos"]) for m in ler_lista(arquivo, "motivos")}
        for arquivo in PASTA.glob("taxonomia_[1-9]_*.yaml")
    }

    assert achados == SUBMOTIVOS_POR_MOTIVO


def test_regras_gerais_sao_da_versao_da_taxonomia_do_catalogo():
    regras = yaml.safe_load((PASTA / "taxonomia_0_regras.yaml").read_text(encoding="utf-8"))

    assert regras["versao"] == "v3.12"
    assert len(regras["regras_gerais"]) == 6
