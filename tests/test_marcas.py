import pytest

from athena.sensor.marcas import Marca, PerguntaJev, marcar

NOUL = PerguntaJev("noul", "Offer?", {"true": "yes", "false": "no"})
CHOICE = PerguntaJev("choice", "Stage", {"asked_refund": "x", "other": "y"})
SCORE = PerguntaJev("score", "Irritation", ["0", "5", "10"])


def test_noul_vira_sim_ou_nao_com_a_confianca_do_lado_escolhido():
    marca = marcar("B1", NOUL, {"type": "noul", "noul": 0.06})

    assert (marca.resposta, marca.prob_sim, marca.margem) == ("nao", 0.06, 0.88)
    assert marca.confianca == pytest.approx(0.94)
    assert marcar("B1", NOUL, {"noul": 0.5}).resposta == "sim"


def test_choice_guarda_a_confianca_e_a_margem():
    resposta = {
        "type": "choice",
        "choice": "asked_refund",
        "probabilities": {"asked_refund": 0.9, "other": 0.1},
        "confidence": 0.9,
    }

    marca = marcar("A3", CHOICE, resposta)

    assert (marca.resposta, marca.confianca, marca.margem) == ("asked_refund", 0.9, 0.8)


def test_score_fica_com_o_nivel_mais_provavel():
    resposta = {"probabilities": {"0": 0.2, "5": 0.7, "10": 0.1}, "confidence": 0.7}

    assert marcar("A4", SCORE, resposta).resposta == "5"


@pytest.mark.parametrize(
    ("pergunta", "resposta"),
    [
        (CHOICE, None),
        (CHOICE, {}),
        (CHOICE, "texto"),
        (CHOICE, {"type": "noul", "noul": 0.4}),
        (CHOICE, {"choice": "inventada", "confidence": 0.9}),
        (CHOICE, {"choice": "other"}),
        (CHOICE, {"choice": "other", "confidence": 1.5}),
        (CHOICE, {"choice": ["other"], "confidence": 0.9}),
        (CHOICE, {"choice": "other", "confidence": 0.9, "probabilities": ["x"]}),
        (NOUL, {"type": "noul"}),
        (NOUL, {"noul": 2}),
        (SCORE, {"confidence": 0.9}),
    ],
)
def test_resposta_que_nao_serve_fica_sem_resposta(pergunta, resposta):
    assert marcar("X", pergunta, resposta) == Marca("X", pergunta.tipo)
