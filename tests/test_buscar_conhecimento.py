import logging
import socket

import pytest

from athena.conhecimento.padroes import Secao, dividir, secoes_dos_padroes
from athena.ferramentas.conhecimento import (
    MAX_CARACTERES,
    MAX_NO_CHAT,
    MAX_TRECHOS,
    buscar_conhecimento,
    com_abertas,
    escolher,
    ordenar,
    procurados,
    termos,
)
from athena.ferramentas.contratos import EntradaConhecimento, SaidaConhecimento


def titulos(pergunta="", motivo=None):
    saida = buscar_conhecimento(EntradaConhecimento(pergunta=pergunta, motivo=motivo))
    return [trecho.titulo for trecho in saida.trechos]


@pytest.mark.parametrize(
    ("pergunta", "motivo", "primeiro"),
    [
        ("limite de caracteres do SMS", None, "SMS"),
        ("ameaças de chargebacks", None, "Chargeback (prioridade máxima)"),
        ("relatou reação", "saude", "Saúde (cuidado obrigatório)"),
        ("", "arrependimento", "Outras reclamações"),
    ],
)
def test_acha_a_secao_certa_em_primeiro_por_pergunta_ou_motivo(pergunta, motivo, primeiro):
    assert titulos(pergunta, motivo)[0] == primeiro


def test_taxa_de_reposicao_traz_a_garantia_entre_as_cinco():
    achados = titulos("Qual a taxa de reposição de estoque?")

    assert "Garantia de Satisfação e devolução" in achados[:MAX_TRECHOS]


@pytest.mark.parametrize(
    "pergunta", ["", "   ", "o que de", "xilofone quântico", "🎯", "qual o valor do pedido?"]
)
def test_pergunta_sem_termo_conhecido_devolve_lista_vazia(pergunta):
    assert titulos(pergunta) == []


def test_palavra_em_quase_toda_secao_nao_conta_e_a_rara_decide():
    secoes = dividir("## Aa\npix lua\n## Bb\npix\n## Cc\npix\n## Dd\nnada")

    ordenadas = ordenar(secoes, {"pix": 1.0, "lua": 1.0})

    assert [secao.titulo for _, secao in ordenadas] == ["Aa"]


def test_escolha_pede_nota_minima_corta_abaixo_de_40_por_cento_e_respeita_o_teto():
    tamanhos = (("L", 8000), ("M", 2000), ("C", 500), ("F", 10))
    longa, media, curta, fraca = (Secao(titulo, "x" * n) for titulo, n in tamanhos)

    assert escolher([(2.9, longa)]) == []
    assert escolher([(10, longa), (5, media), (4, curta), (3.9, fraca)]) == [longa, curta]


def test_mensagem_anterior_pesa_metade_e_os_parentes_entram_mais_leves():
    pesos = procurados(EntradaConhecimento(pergunta="garantia", anterior="rastreio"))

    garantia, rastreio, devolucao, envio = termos("garantia rastreio devolução envio")
    assert (pesos[garantia], pesos[rastreio]) == (1.0, 0.5)
    assert pesos[devolucao] == pytest.approx(0.6)
    assert pesos[envio] == pytest.approx(0.3)


def test_pedido_de_texto_puxa_as_secoes_de_rascunho():
    pesos = procurados(EntradaConhecimento(pergunta="escreve a resposta"))

    assert pesos["estru"] == pesos["ouro"] == pytest.approx(0.6)
    assert "estru" not in procurados(EntradaConhecimento(pergunta="prazo da garantia"))


@pytest.mark.parametrize(
    "pergunta", ["posso reembolsar quanto?", "pode estornar?", "customer wants to cancel the order"]
)
def test_pergunta_comum_de_suporte_acha_secao(pergunta):
    assert titulos(pergunta)


def test_repetir_palavra_trocar_a_ordem_e_texto_enorme_nao_mudam_o_resultado():
    esperado = titulos("chargeback garantia devolução")
    ruido = " ".join(f"zz{n}" for n in range(50_000))

    assert titulos(f"devolução garantia {ruido} garantia chargeback") == esperado


@pytest.mark.parametrize(
    ("texto", "igual"),
    [
        ("Os PRAZOS da DEVOLUÇÃO por ＳＭＳ, para você", "prazo devolucao sms"),
        ("reembolsar estornar cancelar", "reembolso estorno cancelamento"),
        ("clientes e quais mais", ""),
        ("customer refund tracking cancelled order", "reembolso rastreio cancelamento"),
        ("2026 frascos", "2026 frasco"),
    ],
)
def test_termos_ficam_na_raiz_de_cinco_letras_sem_acento_e_sem_palavra_comum(texto, igual):
    assert termos(texto) == termos(igual)
    assert len(termos(texto)) == len(igual.split())


def test_devolve_ate_cinco_secoes_inteiras_por_palavras_sem_rede_e_sem_a_pergunta(
    monkeypatch, caplog
):
    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("usou a rede"))
    caplog.set_level(logging.DEBUG)

    saida = buscar_conhecimento(EntradaConhecimento(pergunta="frase-inventada reembolso"))

    assert len(saida.trechos) == MAX_TRECHOS
    publicados = {s.titulo: s.texto for s in secoes_dos_padroes()}
    assert all(publicados[t.titulo] == t.texto for t in saida.trechos)
    assert {t.fonte for t in saida.trechos} == {"padroes-gex.md"}
    assert "frase-inventada" not in caplog.text + repr(saida)


def test_chat_fica_no_teto_de_trechos_e_avisa_o_pedido_curto_que_nao_abriu():
    secoes = secoes_dos_padroes()
    grandes = [s.titulo for s in sorted(secoes, key=lambda s: -len(s.texto))[:6]]
    busca = buscar_conhecimento(EntradaConhecimento(pergunta="reembolso"))

    cheia = com_abertas(busca, grandes, secoes)
    curta = com_abertas(SaidaConhecimento(trechos=[]), ["e", "cha"], secoes)

    assert len(cheia.trechos) == MAX_NO_CHAT
    assert sum(len(t.texto) for t in cheia.trechos) <= MAX_CARACTERES
    assert set(grandes) - {t.titulo for t in cheia.trechos} == set(cheia.cortadas)
    assert [t.titulo for t in curta.trechos] == ["Chargeback (prioridade máxima)"]
    assert curta.nao_abertas == ["e"] and "SMS" in curta.disponiveis
