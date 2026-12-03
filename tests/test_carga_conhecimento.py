from dataclasses import replace

import pytest
from agno.knowledge.knowledge import Knowledge

from athena.conhecimento import carga
from athena.conhecimento.base import MODELO
from athena.conhecimento.padroes import Secao, padroes_etiquetados
from athena.eventos.registro import TipoEvento, listar
from tests import test_base_conhecimento, test_eventos

base, engine = test_base_conhecimento.base, test_eventos.engine
CUSTO, Falso = test_base_conhecimento.CUSTO, test_base_conhecimento.Falso
CHAVE = "chave-inventada"
PEDIDOS = (
    {},
    {"motivo": "saude"},
    {"canal": "sms"},
    {"plataforma": "clickbank"},
    {"plataforma": "buygoods"},
    {"motivo": "cobranca_preco", "canal": "email", "plataforma": "buygoods"},
)


def achados(montada, pedido, dominio=None):
    filtros = carga.filtro(**pedido, dominio=dominio)
    trechos = montada.vector_db.search("regra", limit=100, filters=filtros)
    return sorted(trecho.name for trecho in trechos)


def esperados(pares, pedido):
    return sorted(secao.titulo for secao, etiqueta in pares if etiqueta.vale(**pedido))


@test_eventos.precisa_banco
def test_carga_repetida_nao_dobra_nem_deixa_sobra_e_o_filtro_segue_a_etiqueta(engine, base):
    montada, falso = base[0], Falso()
    pares = padroes_etiquetados()
    (primeira, etiqueta), (segunda, outra), *resto = pares
    renomeada = (Secao("Seção de nome antigo", primeira.texto), etiqueta)
    restrita = (segunda, replace(outra, plataformas=("clickbank",)))
    anteriores = (renomeada, restrita, *resto)

    assert carga.executar(engine, CHAVE, falso.http, anteriores) == 0
    dominio = carga.dominios(anteriores)
    for pedido in PEDIDOS:
        assert achados(montada, pedido, dominio) == esperados(anteriores, pedido)
    assert segunda.titulo not in achados(montada, {"plataforma": "buygoods"}, dominio)
    for _ in range(2):
        assert carga.executar(engine, CHAVE, falso.http, pares) == 0

    conteudos, total = montada.get_content()
    assert total == len(pares)
    assert sorted(conteudo.name for conteudo in conteudos) == esperados(pares, {})
    assert [conteudo.status for conteudo in conteudos] == ["completed"] * len(pares)
    for pedido in PEDIDOS:
        assert achados(montada, pedido) == esperados(pares, pedido)
    assert len(esperados(pares, {"motivo": "saude"})) < len(pares)
    cargas = listar(engine, tipo=TipoEvento.PASSO)
    assert [(evento.conversaId, evento.duracaoMs) for evento in cargas] == [(None, None)] * 3
    assert cargas[0].dados == {
        "passo": "conhecimento",
        "secoes": len(pares),
        "falhas": 0,
        "chamadasIa": len(pares),
        "custoUsd": pytest.approx(CUSTO * len(pares)),
        "modelo": MODELO,
    }


@test_eventos.precisa_banco
def test_falha_na_carga_diz_a_causa_e_nao_deixa_registro_failed(engine, base, capsys, monkeypatch):
    montada, pares = base[0], padroes_etiquetados()[:2]
    titulos = [secao.titulo for secao, _ in pares]

    assert carga.executar(engine, CHAVE, Falso(dimensoes=0).http, pares) == 1
    saida = capsys.readouterr().out.splitlines()
    for titulo in titulos:
        assert f"FALHOU  {titulo}: a resposta do modelo não trouxe o vetor" in saida
    assert montada.get_content() == ([], 0)

    def quebrar(*args, **campos):
        raise RuntimeError("o banco recusou a gravação\nlinha com o comando")

    with monkeypatch.context() as troca:
        troca.setattr(Knowledge, "insert", quebrar)
        assert carga.executar(engine, CHAVE, Falso().http, pares) == 1
    saida = capsys.readouterr().out.splitlines()
    for titulo in titulos:
        assert f"FALHOU  {titulo}: RuntimeError: o banco recusou a gravação" in saida

    assert carga.executar(engine, CHAVE, Falso().http, pares) == 0
    conteudos, total = montada.get_content()
    assert (total, [conteudo.status for conteudo in conteudos]) == (2, ["completed"] * 2)
    assert carga.executar(engine, CHAVE, Falso(dimensoes=0).http, pares) == 1
    assert achados(montada, {}, carga.dominios(pares)) == sorted(titulos)
