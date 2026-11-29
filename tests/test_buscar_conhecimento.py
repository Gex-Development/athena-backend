import logging
import socket

import pytest

from athena.conhecimento.padroes import dividir, secoes_dos_padroes
from athena.ferramentas.conhecimento import MAX_TRECHOS, buscar_conhecimento, ordenar, termos
from athena.ferramentas.contratos import EntradaConhecimento


def titulos(pergunta="", motivo=None):
    saida = buscar_conhecimento(EntradaConhecimento(pergunta=pergunta, motivo=motivo))
    return [trecho.titulo for trecho in saida.trechos]


@pytest.mark.parametrize(
    ("pergunta", "motivo", "primeiro"),
    [
        ("Qual a taxa de reposição de estoque?", None, "Garantia de Satisfação e devolução"),
        ("limite de caracteres do SMS", None, "SMS"),
        ("ameaças de chargebacks", None, "Chargeback (prioridade máxima)"),
        ("relatou reação", "saude", "Saúde (cuidado obrigatório)"),
        ("", "arrependimento", "Outras reclamações"),
    ],
)
def test_acha_a_secao_certa_por_pergunta_ou_motivo(pergunta, motivo, primeiro):
    assert titulos(pergunta, motivo)[0] == primeiro


@pytest.mark.parametrize("pergunta", ["", "   ", "o que de", "xilofone quântico", "🎯"])
def test_pergunta_sem_termo_conhecido_devolve_lista_vazia(pergunta):
    assert titulos(pergunta) == []


@pytest.mark.parametrize(
    ("markdown", "esperados"),
    [
        ("## B\npix pix\n## Pix\nx", ["Pix", "B"]),
        ("## B\npix pix pix\n## Pix\nx", ["B", "Pix"]),
        ("## Pix\nx\n## B\npix pix pix", ["Pix", "B"]),
        ("## B\npix pix\n## A\npix\n## Raro\nlua\n## C\npix", ["Raro", "B", "A", "C"]),
    ],
)
def test_titulo_conta_tres_vezes_e_palavra_rara_vale_mais(markdown, esperados):
    assert [s.titulo for s in ordenar(dividir(markdown), {"pix", "lua"})] == esperados


def test_repetir_palavra_trocar_a_ordem_e_texto_enorme_nao_mudam_o_resultado():
    esperado = titulos("chargeback garantia devolução")
    ruido = " ".join(f"zz{n}" for n in range(50_000))

    assert titulos(f"devolução garantia {ruido} garantia chargeback") == esperado


@pytest.mark.parametrize(
    ("texto", "igual"),
    [
        ("Os PRAZOS da DEVOLUÇÃO por ＳＭＳ, para você", "prazo devolucao sms"),
        ("devoluções valores possíveis itens hífens", "devolução valor possível item hífen"),
        ("meses vezes gases países doses frases", "mês vez gás país dose frase"),
        ("úteis difíceis perfis azuis espanhóis", "útil difícil perfil azul espanhol"),
        ("livres febres leis reais portugueses", "livre febre lei real português"),
        ("mudanca_de_ideia E-MAILS e\u2011mail", "mudança ideia email email"),
        ("clientes e quais mais", ""),
    ],
)
def test_termos_ignoram_acento_caixa_plural_hifen_e_palavra_comum(texto, igual):
    assert termos(texto) == termos(igual)
    assert len(termos(texto)) == len(igual.split())


def test_devolve_ate_tres_secoes_inteiras_sem_rede_e_sem_mostrar_a_pergunta(monkeypatch, caplog):
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("usou a rede"))
    caplog.set_level(logging.DEBUG)

    saida = buscar_conhecimento(EntradaConhecimento(pergunta="frase-inventada reembolso"))

    assert len(saida.trechos) == MAX_TRECHOS
    publicados = {s.titulo: s.texto for s in secoes_dos_padroes()}
    assert all(publicados[t.titulo] == t.texto for t in saida.trechos)
    assert {t.fonte for t in saida.trechos} == {"padroes-gex.md"}
    assert "frase-inventada" not in caplog.text + repr(saida)
