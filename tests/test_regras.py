import pytest
from sqlalchemy import text

from athena.conhecimento.padroes import ARQUIVO, Secao, padroes_etiquetados, secoes_dos_padroes
from athena.conhecimento.regras import juntar, regras_etiquetadas, secoes_atuais, texto_atual
from athena.ferramentas.conhecimento import buscar_conhecimento
from athena.ferramentas.contratos import EntradaConhecimento
from tests import test_eventos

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
def test_regra_do_banco_vale_na_busca_no_redator_e_na_carga(banco):
    pares = padroes_etiquetados()
    secao, apagada = pares[0][0], pares[1][0]
    editada = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    assert secoes_atuais(banco) is secoes_dos_padroes()
    assert texto_atual(banco) == ARQUIVO.read_text(encoding="utf-8")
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
    padroes = texto_atual(banco)
    assert padroes.startswith(ARQUIVO.read_text(encoding="utf-8").splitlines()[0])
    assert editada in padroes and DA_NOVA in padroes
    assert secao.texto not in padroes and apagada.texto not in padroes
    etiquetadas = regras_etiquetadas(banco)
    assert apagada.titulo not in {s.titulo for s, _ in etiquetadas}
    assert etiquetadas[-1][1].vale(motivo="saude", canal="sms", plataforma="outra")
