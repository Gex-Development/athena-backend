import hashlib
import json
from typing import Any

import yaml

from athena.sensor.catalogo import DIR_CATALOGO, VERSAO_CATALOGO, carregar, ler_lista

PASTA = DIR_CATALOGO / VERSAO_CATALOGO
CATALOGO = carregar()
SHA_PERGUNTAS = "c972b8b974d26ef40462549c1e7aa126784d6956978246451fd23a59bb99977a"
SHA_TAXONOMIA = "bf95d4f467ee777d87a59cbb4366b87ef097a070ce749f3b206b684694e6302e"


def assinatura(dados: Any) -> str:
    texto = json.dumps(dados, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode()).hexdigest()


def juntar(padrao: str, campo: str) -> list:
    return [item for arquivo in sorted(PASTA.glob(padrao)) for item in ler_lista(arquivo, campo)]


def test_perguntas_e_taxonomia_sao_iguais_as_da_poc_menos_a_palavra_da_b2_e_o_status():
    perguntas = juntar("bloco_*.yaml", "perguntas")
    b2 = next(p for p in perguntas if p["codigo"] == "B2")
    b2["instrucao"] = b2["instrucao"].replace("answer nenhuma", "answer none")
    taxonomia = yaml.safe_load((PASTA / "taxonomia_0_regras.yaml").read_text(encoding="utf-8"))
    taxonomia["motivos"] = juntar("taxonomia_[1-9]_*.yaml", "motivos")
    status = taxonomia.pop("status")
    taxonomia["status"] = "proposta_para_revisao"

    assert assinatura(perguntas) == SHA_PERGUNTAS
    assert assinatura(taxonomia) == SHA_TAXONOMIA
    assert status == "publicada"


def test_tem_15_motivos_64_submotivos_e_32_perguntas():
    blocos = ("A_cliente", "B_agente", "C_fechamento")

    assert len(CATALOGO.motivos) == 15
    assert sum(len(m.submotivos) for m in CATALOGO.motivos) == 64
    assert [len(CATALOGO.bloco(b)) for b in blocos] == [11, 5, 16]


def test_toda_opcao_de_motivo_e_de_submotivo_tem_codigo():
    for opcao in CATALOGO.perguntas["C1"].opcoes():
        motivo = CATALOGO.motivo(opcao)
        codigos = {s.opcao: s.codigo for s in motivo.submotivos}
        if codigos:
            assert set(codigos) == CATALOGO.perguntas[motivo.pergunta].opcoes()
