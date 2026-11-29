import re
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest
from sqlglot import exp

from athena.lake import esquema

RAIZ = Path(__file__).resolve().parent.parent
SEGREDO = re.compile(
    r"password|passwd|senha|secret|token|api_?key|private_?key|access_?key|encrypted|_digest$"
    r"|^salt$|_salt$|cvv|cvc|security_code|credential|provider_config",
    re.I,
)
CUSTO = re.compile(
    r"cogs|profit|lucro|margin|margem|comiss|commission|payout|revenue_share|markup|custo|cost"
    r"|taxa|afiliado|affiliate",
    re.I,
)
DRIVER_MYSQL = re.compile(r"(import|from) (\w*mysql\w*)|mysql(\+\w+)?://", re.I)
PESSOAL = re.compile(r"e_?mail|fone|phone|nome_cliente|endereco|address|cpf|documento", re.I)
TIPOS = {
    "DATE": "dt_dia", "TIMESTAMP": "dt_transacao_utc",
    "INTEGER": "qt_unidades nr_ciclo fl_recorrente fl_teste",
    "DECIMAL": "vl_preco_usd vl_iva_usd vl_frete_cobrado_usd vl_cupom_desconto_usd vl_coletado_usd",
    "VARCHAR": "cd_gateway id_transacao id_transacao_gateway id_grupo_pedido id_cliente id_conta "
    "id_oferta nm_oferta id_produto_casa nm_produto cd_tipo_item cd_tipo_venda "
    "cd_metodo_pagamento ds_cupom",
}  # fmt: skip


@pytest.mark.parametrize("proibida", [SEGREDO, CUSTO, PESSOAL])
def test_catalogo_nao_tem_segredo_custo_nem_dado_pessoal_em_claro(proibida):
    assert [nome for nome in esquema.COLUNAS if proibida.search(nome)] == []


@pytest.mark.parametrize(
    "nome", ["vl_comissao_afiliado_usd", "vl_taxa_gateway_usd", "id_afiliado", "vl_custo_usd"]
)
def test_regra_de_custo_pega_as_colunas_conhecidas_fora_do_catalogo(nome):
    assert CUSTO.search(nome)
    assert nome not in esquema.COLUNAS


def test_ancoras_e_particoes_existem_no_catalogo():
    assert set(esquema.COLUNAS) >= esquema.ANCORAS
    assert set(esquema.PARTICOES) <= set(esquema.COLUNAS)
    assert esquema.COLUNAS[esquema.COLUNA_DE_DATA].tipo == "date"


def test_nomes_sao_minusculos_e_os_tipos_o_sqlglot_conhece():
    for nome, coluna in esquema.COLUNAS.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]*", nome)
        assert exp.DataType.build(coluna.tipo, dialect="athena")
        assert coluna.descricao


def test_esquema_do_sqlglot_so_tem_a_fct_transacoes():
    esperado = {
        "awsdatacatalog": {"gex_db_prod_silver": {"fct_transacoes": {"dt_dia": "DATE"}}},
    }
    montado = esquema.esquema_sqlglot()
    colunas = montado["awsdatacatalog"]["gex_db_prod_silver"]["fct_transacoes"]

    assert set(colunas) == set(esquema.COLUNAS)
    por_tipo = {t: " ".join(n for n in colunas if colunas[n] == t) for t in colunas.values()}
    assert por_tipo == TIPOS
    colunas_de_data = {nome: tipo for nome, tipo in colunas.items() if tipo == "DATE"}
    montado["awsdatacatalog"]["gex_db_prod_silver"]["fct_transacoes"] = colunas_de_data
    assert montado == esperado


def test_versao_do_sqlglot_e_exata():
    projeto = tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))

    assert f"sqlglot=={version('sqlglot')}" in projeto["project"]["dependencies"]


def test_backend_nao_tem_driver_de_mysql():
    trava = (RAIZ / "uv.lock").read_text(encoding="utf-8")
    codigo = [a.read_text(encoding="utf-8") for a in (RAIZ / "athena").rglob("*.py")]

    assert not re.search(r'^name = "\S*mysql\S*"', trava, re.M | re.I)
    assert not [texto for texto in codigo if DRIVER_MYSQL.search(texto)]
