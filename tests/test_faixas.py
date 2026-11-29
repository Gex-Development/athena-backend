import pytest
from pydantic import ValidationError

from athena.ferramentas.contratos import Confianca
from athena.sensor.faixas import Cortes, faixa, margem

CORTES = Cortes(alto=0.85, baixo=0.65)


@pytest.mark.parametrize(
    ("p", "esperado"),
    [
        (0.94, "alta"),
        (0.06, "alta"),
        (0.85, "alta"),
        (0.15, "alta"),
        (0.68, "a_confirmar"),
        (0.32, "a_confirmar"),
        (0.65, "a_confirmar"),
        (0.64, "indefinido"),
        (0.51, "indefinido"),
    ],
)
def test_noul_usa_o_lado_mais_provavel(p, esperado):
    assert faixa("noul", p, CORTES) == Confianca(esperado)


@pytest.mark.parametrize("tipo", ["choice", "score"])
def test_choice_e_score_usam_a_confianca_sem_espelhar(tipo):
    assert faixa(tipo, 0.90, CORTES) == Confianca.ALTA
    assert faixa(tipo, 0.70, CORTES) == Confianca.A_CONFIRMAR
    assert faixa(tipo, 0.10, CORTES) == Confianca.INDEFINIDO


def test_sem_resposta_fica_indefinido():
    assert faixa("choice", None, CORTES) == Confianca.INDEFINIDO


@pytest.mark.parametrize("valor", [1.2, -0.1, float("nan")])
def test_resposta_fora_de_zero_a_um_e_recusada(valor):
    with pytest.raises(ValueError, match="fora de 0 a 1"):
        faixa("noul", valor, CORTES)


def test_tipo_desconhecido_e_recusado():
    with pytest.raises(ValueError, match="desconhecido"):
        faixa("xpto", 0.5, CORTES)


@pytest.mark.parametrize(("alto", "baixo"), [(0.65, 0.85), (0.7, 0.7), (1, 0.5), (0.8, 0)])
def test_cortes_invalidos_sao_recusados(alto, baixo):
    with pytest.raises(ValidationError):
        Cortes(alto=alto, baixo=baixo)


def test_margem_e_a_distancia_entre_as_duas_maiores():
    assert margem({"a": 0.6, "b": 0.3, "outro": 0.1}) == pytest.approx(0.3)
    assert margem({"a": 1.0}) == pytest.approx(1.0)
    assert margem({}) is None
    assert margem(None) is None
