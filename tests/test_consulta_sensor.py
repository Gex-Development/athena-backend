from unittest.mock import Mock

import httpx
import pytest

from athena.ia import openrouter
from athena.ia.openrouter import ErroModelo, ErroTempo
from athena.sensor import consulta
from athena.sensor.consulta import Resposta, Sensor
from athena.sensor.cortes import saturar
from athena.sensor.estado import Msg, montar
from athena.sensor.faixas import Cortes
from tests.jev_falso import CATALOGO, JevFalso, JevLento, escolha

ESTADO = montar([Msg("cliente", "t", "oi")], 0, "email")


def perguntar(jev, codigo="C1", cortes=None):
    return jev.sensor(cortes).abrir(7, ESTADO).perguntar(codigo)


def test_pergunta_uma_coisa_na_sessao_da_conversa_e_devolve_o_custo():
    jev = JevFalso(escolha("Saúde"))

    assert perguntar(jev) == Resposta("Saúde", "alta", 0.01)
    [pedido] = jev.pedidos
    assert (list(pedido["questions"]), pedido["session_id"]) == (["C1"], "conv-7")


@pytest.mark.parametrize(
    ("codigo", "jev", "esperada"),
    [
        ("C1", JevFalso(None), (None, "indefinido", 0.01)),
        ("C1", JevFalso(escolha("Saúde", 0.01)), ("Saúde", "indefinido", 0.01)),
        ("C1", JevFalso(escolha("Saúde"), custo=None), ("Saúde", "alta", None)),
        ("A5", JevFalso({"type": "noul", "noul": 0.05}), ("nao", "alta", 0.01)),
        ("A5", JevFalso({"type": "noul", "noul": 0.95}), ("sim", "alta", 0.01)),
    ],
)
def test_devolve_a_opcao_a_confianca_e_o_custo_sem_inventar(codigo, jev, esperada):
    assert perguntar(jev, codigo) == Resposta(*esperada)


def test_pergunta_fora_do_catalogo_nao_chama_o_jev():
    jev = JevFalso()

    with pytest.raises(ValueError, match="pergunta fora do catálogo"):
        perguntar(jev, "Z9")
    assert jev.pedidos == []


@pytest.mark.parametrize(
    ("cortes", "confianca"),
    [
        ({}, "alta"),
        ({"C2_saude": Cortes(alto=0.99, baixo=0.97)}, "alta"),
        ({"c1": Cortes(alto=0.99, baixo=0.97)}, "alta"),
        ({"C1": Cortes(alto=0.96, baixo=0.9)}, "a_confirmar"),
        ({"C1": Cortes(alto=0.99, baixo=0.97)}, "indefinido"),
    ],
)
def test_corte_certificado_vence_o_do_catalogo_so_na_pergunta_dele(cortes, confianca):
    assert perguntar(JevFalso(escolha("Saúde", 0.95)), cortes=cortes).confianca == confianca


def test_falha_ao_ler_os_cortes_sobe_antes_de_chamar_o_jev():
    jev, falhar = JevFalso(), Mock(side_effect=TimeoutError)

    with pytest.raises(TimeoutError):
        Sensor(CATALOGO, falhar, "chave", jev.sensor().cliente).abrir(7, ESTADO)
    assert jev.pedidos == []


@pytest.mark.parametrize(
    ("falha", "chamadas"),
    [(httpx.ConnectTimeout("x"), 2), (httpx.Response(503), 2), (httpx.ReadTimeout("x"), 1)],
)
def test_tenta_ate_duas_vezes_e_nao_repete_leitura_lenta(monkeypatch, falha, chamadas):
    monkeypatch.setattr(openrouter.time, "sleep", lambda _: None)
    jev = JevFalso(falha, falha)

    with pytest.raises(ErroModelo):
        perguntar(jev)
    assert jev.esperas == [12.0] * chamadas


def test_cortes_sao_lidos_uma_vez_para_todas_as_perguntas():
    ler = Mock(return_value={"C1": Cortes(alto=0.99, baixo=0.97)})
    jev = JevFalso(escolha("Saúde"), escolha("Saúde"))
    aberta = Sensor(CATALOGO, ler, "chave", jev.sensor().cliente).abrir(7, ESTADO)

    assert [aberta.perguntar("C1").confianca for _ in "12"] == ["indefinido"] * 2
    ler.assert_called_once_with()


def test_estado_grande_e_lento_para_no_orcamento_da_consulta(monkeypatch):
    grande = httpx.Response(400, text="max_tokens_exceeded")
    jev = JevLento((12, grande), (11, grande), (4, escolha("Saúde")))
    monkeypatch.setattr(openrouter, "time", jev)
    monkeypatch.setattr(consulta, "time", jev)
    longa = montar([Msg("cliente", "t", "x" * 3000)] * 60, 59, "email")
    cliente = jev.sensor().cliente
    aberta = Sensor(CATALOGO, lambda: jev.passar(2) or {}, "chave", cliente).abrir(7, longa)

    with pytest.raises(ErroModelo):
        aberta.perguntar("C1")
    with pytest.raises(ErroTempo):
        aberta.perguntar("C1")
    assert (jev.agora, jev.esperas) == (consulta.ORCAMENTO, [12, 12, 1])


def test_chave_e_conversa_nao_aparecem_no_repr():
    estado = montar([Msg("cliente", "t", "texto-inventado")], 0, "email")
    visivel = repr(Sensor(CATALOGO, dict, "segredo").abrir(7, estado))

    assert "segredo" not in visivel
    assert "texto-inventado" not in visivel


@pytest.mark.parametrize(
    ("alto", "baixo"), [(0.85, 0.65), (1, 1), (1, 0.9), (0, 0), (0.8, 0.8), (0.5, 0)]
)
def test_corte_que_o_banco_aceita_vira_corte_valido(alto, baixo):
    cortes = saturar(alto, baixo)

    assert (cortes.alto, cortes.baixo) == pytest.approx((alto, baixo), abs=2.1e-6)
