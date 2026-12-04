import logging
from unittest.mock import Mock

import httpx
import pytest

from athena.ferramentas.classificar import SEM_FALA, classificar_conversa
from athena.ferramentas.contratos import EntradaClassificacao
from athena.ia import openrouter
from athena.ia.openrouter import ErroFormato, ErroModelo, ErroSemSaldo
from athena.sensor import consulta
from athena.sensor.consulta import Sensor
from athena.sensor.faixas import Cortes
from tests.jev_falso import CATALOGO, JevFalso, JevLento, escolha

TEXTO = "frase-inventada-do-cliente"
CONTATO = {"fone": 5511999998888, "total": 69.9, "a@exemplo.com": 2, "b@exemplo.com": None}
RESUMO = {"meio-emoji \ud83d": "\ud800", "contato": [CONTATO]}
SEM_CONTATO = {"fone": "[PHONE]", "total": 69.9, "[EMAIL]": 2, "[EMAIL] 4": None}
GRANDE = httpx.Response(400, text="max_tokens_exceeded")


@pytest.fixture(autouse=True)
def sem_espera(monkeypatch):
    monkeypatch.setattr(openrouter.time, "sleep", lambda _: None)


def fala(minuto, texto=TEXTO, autor="cliente"):
    return {"autor": autor, "em_utc": f"2026-11-27T12:{minuto:02}:00-03:00", "texto": texto}


def entrada(*falas):
    return EntradaClassificacao(
        conversa_id=7, canal="sms", falas=falas or [fala(0)], produto="Alpha", resumo_pedido=RESUMO
    )


def classificar(jev, *falas):
    return classificar_conversa(entrada(*falas), jev.sensor())


def test_motivo_e_submotivo_com_confianca_alta_saem_com_o_codigo_do_catalogo():
    jev = JevFalso(escolha("Cobrança & Preço"), escolha("Achou caro"))

    assert classificar(jev).model_dump() == {
        "classificacao": {
            "motivo": "cobranca_preco",
            "submotivo": "achou_caro",
            "provavel": None,
            "confianca": "alta",
            "versao_catalogo": "v3.4",
        },
        "custo_usd": 0.02,
        "falha_do_submotivo": None,
    }
    assert jev.perguntas == ["C1", "C2_cobranca_preco"]
    assert {pedido["session_id"] for pedido in jev.pedidos} == {"conv-7"}


@pytest.mark.parametrize("motivo", CATALOGO.motivos, ids=lambda m: m.codigo)
def test_todo_motivo_do_catalogo_sai_com_os_seus_submotivos(motivo):
    for submotivo in motivo.submotivos:
        jev = JevFalso(escolha(motivo.opcao), escolha(submotivo.opcao))
        lida = classificar(jev).classificacao
        assert (lida.motivo, lida.submotivo) == (motivo.codigo, submotivo.codigo)
    if not motivo.submotivos:
        jev = JevFalso(escolha(motivo.opcao))
        saida = classificar(jev)
        assert (saida.classificacao.motivo, saida.custo_usd) == (motivo.codigo, 0.01)
        assert (saida.classificacao.submotivo, jev.perguntas) == (None, ["C1"])


@pytest.mark.parametrize(
    ("confianca", "faixa", "provavel"),
    [(0.84, "a_confirmar", "saude"), (0.65, "a_confirmar", "saude"), (0.64, "indefinido", None)],
)
def test_sem_confianca_alta_nao_ha_motivo_nem_segunda_chamada(confianca, faixa, provavel):
    jev = JevFalso(escolha("Saúde", confianca))
    saida = classificar(jev).classificacao
    assert (saida.motivo, saida.submotivo) == (None, None)
    assert (saida.confianca, saida.provavel) == (faixa, provavel)
    assert jev.perguntas == ["C1"]


@pytest.mark.parametrize("resposta", [None, escolha("Reação ao usar", 0.84)])
def test_submotivo_sem_confianca_alta_fica_vazio_e_o_motivo_continua(resposta):
    saida = classificar(JevFalso(escolha("Saúde"), resposta))

    assert (saida.classificacao.motivo, saida.classificacao.submotivo) == ("saude", None)
    assert (saida.custo_usd, saida.falha_do_submotivo) == (0.02, None)


def test_corte_certificado_vale_para_o_submotivo_e_e_lido_uma_vez():
    ler = Mock(return_value={"C2_saude": Cortes(alto=0.99, baixo=0.5)})
    jev = JevFalso(escolha("Saúde"), escolha("Reação ao usar", 0.95))
    saida = classificar_conversa(entrada(), Sensor(CATALOGO, ler, "chave", jev.sensor().cliente))

    assert (saida.classificacao.motivo, saida.classificacao.submotivo) == ("saude", None)
    ler.assert_called_once_with()


def test_estado_vai_so_com_o_cliente_em_ordem_hora_utc_canal_produto_e_pedido_sem_meio_emoji():
    jev = JevFalso(escolha("outro"))

    agente = fala(3, "resposta", "agente")
    classificar(jev, fala(5, "segunda \ud83d"), agente, fala(1, "primeira ana@exemplo.com"))

    primeira = {"i": 1, "from": "customer", "t": "2026-11-27T15:01:00+00:00"}
    segunda = {"i": 2, "from": "customer", "t": "2026-11-27T15:05:00+00:00"}
    assert jev.pedidos[0]["state"] == {
        "channel": "sms",
        "conversation": [primeira | {"text": "primeira [EMAIL]"}, segunda | {"text": "segunda ?"}],
        "inbox_product": "Alpha",
        "order_summary": {"meio-emoji ?": "?", "contato": [SEM_CONTATO]},
    }


@pytest.mark.parametrize("custo", [None, "NaN", "Infinity", "n/d", True, -0.01, 10**400])
@pytest.mark.parametrize("respostas", [["outro"], ["Saúde", "Reação ao usar"]])
def test_custo_desconhecido_ou_invalido_fica_desconhecido_e_nao_perde_o_motivo(custo, respostas):
    saida = classificar(JevFalso(*map(escolha, respostas), custo=custo))
    assert saida.custo_usd is None
    assert saida.classificacao.motivo is not None


@pytest.mark.parametrize("custos", [(None, 0.01), (0.01, None)])
def test_custo_desconhecido_em_uma_das_chamadas_deixa_o_total_desconhecido(custos):
    answers = {"C1": escolha("Saúde"), "C2_saude": escolha("Reação ao usar")}
    corpos = [{"answers": answers, "usage": {"cost": custo}} for custo in custos]
    saida = classificar(JevFalso(*[httpx.Response(200, json=corpo) for corpo in corpos]))
    assert (saida.custo_usd, saida.classificacao.submotivo) == (None, "efeito_colateral")


@pytest.mark.parametrize(
    ("falhas", "nome"),
    [
        ([httpx.Response(402)], "ErroSemSaldo"),
        ([httpx.ConnectTimeout(TEXTO)] * 2, "ErroModelo"),
        ([httpx.Response(500, text=TEXTO)] * 2, "ErroModelo"),
        ([httpx.DecodingError(TEXTO)], "ErroModelo"),
        ([escolha("Submotivo inventado")], "ErroFormato"),
        ([escolha("Reação ao usar", 10**400)], "ErroFormato"),
        ([httpx.Response(200, text='{"usage": {"input_tokens": 1e400}}')], "ErroFormato"),
    ],
)
def test_falha_do_submotivo_preserva_o_motivo_e_deixa_o_custo_desconhecido(falhas, nome):
    saida = classificar(JevFalso(escolha("Saúde"), *falhas))
    assert (saida.classificacao.motivo, saida.classificacao.submotivo) == ("saude", None)
    assert (saida.falha_do_submotivo, saida.custo_usd) == (nome, None)


def test_falha_do_motivo_sobe_sem_o_texto_do_cliente(caplog):
    jev = JevFalso(*[httpx.Response(503, text=TEXTO)] * 2)

    with caplog.at_level(logging.DEBUG), pytest.raises(ErroModelo) as falha:
        classificar(jev)
    assert jev.perguntas == ["C1", "C1"]
    assert TEXTO not in caplog.text + repr(falha.value)
    outras = {ErroSemSaldo: httpx.Response(402), ErroFormato: escolha("Motivo inventado")}
    for tipo, resposta in outras.items():
        with pytest.raises(tipo):
            classificar(JevFalso(resposta))


@pytest.mark.parametrize(
    ("passos", "nome"),
    [
        ([(11, escolha("Saúde")), (13, None)], "ErroModelo"),
        ([(11.9, GRANDE), (11.9, GRANDE), (1.5, escolha("Saúde"))], "ErroTempo"),
    ],
)
def test_submotivo_sem_tempo_nao_perde_o_motivo(monkeypatch, passos, nome):
    jev = JevLento(*passos)
    monkeypatch.setattr(openrouter, "time", jev)
    monkeypatch.setattr(consulta, "time", jev)
    saida = classificar(jev, *[fala(minuto) for minuto in range(45)])

    assert (saida.classificacao.motivo, saida.classificacao.submotivo) == ("saude", None)
    assert (saida.falha_do_submotivo, jev.demoras) == (nome, [])


def test_conversa_so_de_agente_segue_a_regra_do_catalogo_sem_chamar_o_jev():
    jev, (codigo, submotivo) = JevFalso(), SEM_FALA
    [motivo] = [m for m in CATALOGO.motivos if m.codigo == codigo]

    saida = classificar(jev, fala(0, autor="agente"))

    assert submotivo in {s.codigo for s in motivo.submotivos}
    assert (saida.classificacao.motivo, saida.classificacao.submotivo) == SEM_FALA
    assert (saida.classificacao.confianca, saida.custo_usd, jev.pedidos) == ("alta", 0.0, [])


def test_fala_vazia_do_cliente_vai_para_o_jev_e_sem_resposta_fica_indefinida():
    jev = JevFalso(None)
    saida = classificar(jev, fala(0, "")).classificacao

    assert (saida.motivo, saida.provavel, saida.confianca) == (None, None, "indefinido")
    assert jev.perguntas == ["C1"]
