from athena.ferramentas.regras import CELULA_POR_MOTIVO, MOTIVOS_SO_HUMANO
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


def test_motivo_da_taxonomia_tem_celula_e_os_sensiveis_vao_so_para_humano():
    motivos = {m for por_arquivo in SUBMOTIVOS_POR_MOTIVO.values() for m in por_arquivo}

    assert motivos <= set(CELULA_POR_MOTIVO)
    assert {"saude", "confianca_fraude", "compra_nao_reconhecida"} == MOTIVOS_SO_HUMANO
