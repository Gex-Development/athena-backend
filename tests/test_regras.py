from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from athena.agentes.redacao import Redator
from athena.conhecimento import carga
from athena.conhecimento.padroes import Secao, padroes_etiquetados, secoes_dos_padroes
from athena.conhecimento.regras import juntar, regras_etiquetadas, secoes_atuais
from athena.eventos.medicao import Medicao, Passo
from athena.ferramentas.conhecimento import buscar_conhecimento
from athena.ferramentas.contratos import EntradaConhecimento
from tests import test_eventos
from tests.jev_falso import CATALOGO
from tests.test_ferramentas_do_agente import funcoes, usar
from tests.test_redacao_do_fluxo import Modelo, caso
from tests.test_redator import CERTA
from tests.test_redator_configuracao import CERTA as CONFIGURACAO
from tests.test_redator_configuracao import engine_com

engine = test_eventos.engine
PERGUNTA = EntradaConhecimento(pergunta="zarpelim")
NOVA = "Regra nova do painel"
DA_NOVA = "### Regra nova do painel\n\nAceite a troca-inventada em 45 dias."
GRAVAR = text(
    "INSERT INTO athena.regras (titulo, regra, alterado_por, apagada) "
    "VALUES (:titulo, :regra, 'ana@gex.test', :apagada)"
)


@pytest.fixture
def banco(engine):
    limpar = text("TRUNCATE athena.regras, athena.regras_historico")
    with engine.begin() as conexao:
        conexao.execute(limpar)
    yield engine
    with engine.begin() as conexao:
        conexao.execute(limpar)


def test_salva_vence_o_arquivo_apagada_sai_e_titulo_novo_entra_no_fim():
    a, b, c = Secao("A", "texto A"), Secao("B", "texto B"), Secao("C", "texto C")

    juntas = juntar([a, b, c], {"A": "novo A", "B": None, "D": "texto D"})

    assert juntas == (Secao("A", "novo A"), c, Secao("D", "texto D"))


@test_eventos.precisa_banco
def test_regra_do_banco_vale_na_busca_e_nas_etiquetas_da_carga(banco):
    pares = padroes_etiquetados()
    secao, apagada = pares[0][0], pares[1][0]
    editada = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    assert secoes_atuais(banco) is secoes_dos_padroes()
    assert buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos == []

    with banco.begin() as conexao:
        for titulo, regra, fora in (
            (secao.titulo, editada, False),
            (apagada.titulo, apagada.texto, True),
            (NOVA, DA_NOVA, False),
        ):
            conexao.execute(GRAVAR, {"titulo": titulo, "regra": regra, "apagada": fora})

    achados = buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos
    assert [(trecho.titulo, trecho.texto) for trecho in achados] == [(secao.titulo, editada)]
    atuais = {s.titulo: s.texto for s in secoes_atuais(banco)}
    assert (atuais[secao.titulo], atuais[NOVA]) == (editada, DA_NOVA)
    assert apagada.titulo not in atuais
    etiquetadas = regras_etiquetadas(banco)
    assert apagada.titulo not in {s.titulo for s, _ in etiquetadas}
    assert etiquetadas[-1][1].vale(motivo="saude", canal="sms", plataforma="outra")


def test_regra_salva_chega_a_ferramenta_do_chat_ao_redator_e_a_carga(monkeypatch):
    titulo = "Regras de ouro (prevalecem em qualquer conflito)"
    editada = f"## {titulo}\n\nZarpelim: aceite a devolução em 45 dias."
    banco = engine_com(CONFIGURACAO)
    banco.regras = [SimpleNamespace(titulo=titulo, regra=editada, apagada=False)]
    modelo, lidas = Modelo(CERTA), []
    http = httpx.Client(transport=httpx.MockTransport(modelo.responder))
    medicao = Medicao(passo=Passo.REDACAO, versao_catalogo="v3.4", conversa_id=77)
    ajustes = SimpleNamespace(log_level="WARNING", openrouter_api_key="chave")
    monkeypatch.setattr(carga, "get_settings", lambda: ajustes)
    monkeypatch.setattr(carga, "configurar_logs", lambda _: None)
    monkeypatch.setattr(carga, "get_engine", lambda: banco)
    monkeypatch.setattr(carga, "executar", lambda *partes: lidas.extend(partes[-1]) or 0)

    aberta = usar("buscar_conhecimento", funcoes(engine=banco), secoes=["regras de ouro"])
    Redator(banco, CATALOGO, "chave", http)(caso(), medicao)

    assert aberta["trechos"][0]["texto"] == editada
    assert "Zarpelim" in modelo.corpos[0]["messages"][0]["content"]
    assert carga.principal() == 0
    assert [secao.texto for secao, _ in lidas if secao.titulo == titulo] == [editada]
