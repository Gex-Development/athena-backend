import pytest

from athena.sensor.marcas import Marca, PerguntaJev, marcar

NOUL = PerguntaJev("noul", "Offer?", {"true": "yes", "false": "no"})
CHOICE = PerguntaJev("choice", "Stage", {"asked_refund": "x", "other": "y"})
SCORE = PerguntaJev("score", "Irritation", ["calm", "annoyed", "furious"])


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
    resposta = {"probabilities": {"0": 0.2, "1": 0.7, "2": 0.1}, "confidence": 0.7}

    assert marcar("A4", SCORE, resposta).resposta == "1"


INVERTIDA = {
    "choice": "other",
    "confidence": 0.9,
    "probabilities": {"asked_refund": 0.9, "other": 0.1},
}
FORA_DA_FAIXA = {"choice": "other", "confidence": 0.9, "probabilities": {"other": 2.0}}
FORA_DA_LISTA = {"choice": "other", "confidence": 0.9, "probabilities": {"other": 0.9, "nova": 0.1}}
NAN = {"choice": "other", "confidence": 0.9, "probabilities": {"other": float("nan")}}


@pytest.mark.parametrize(
    ("pergunta", "resposta", "descarte"),
    [
        (CHOICE, None, "ausente"),
        (CHOICE, {}, "KeyError"),
        (CHOICE, "texto", "AttributeError"),
        (CHOICE, {"type": "noul", "noul": 0.4}, "ValueError"),
        (CHOICE, {"choice": "inventada", "confidence": 0.9}, "ValueError"),
        (CHOICE, {"choice": "other"}, "KeyError"),
        (CHOICE, {"choice": "other", "confidence": 1.5}, "ValueError"),
        (CHOICE, {"choice": ["other"], "confidence": 0.9}, "TypeError"),
        (CHOICE, {"choice": "other", "confidence": 0.9, "probabilities": ["x"]}, "AttributeError"),
        (CHOICE, INVERTIDA, "ValueError"),
        (CHOICE, FORA_DA_FAIXA, "ValueError"),
        (CHOICE, FORA_DA_LISTA, "ValueError"),
        (CHOICE, NAN, "ValueError"),
        (NOUL, {"type": "noul"}, "KeyError"),
        (NOUL, {"noul": 2}, "ValueError"),
        (SCORE, {"confidence": 0.9}, "ValueError"),
        (SCORE, {"confidence": 0.9, "probabilities": {"7": 0.9}}, "ValueError"),
    ],
)
def test_resposta_que_nao_serve_fica_sem_resposta_e_diz_o_motivo(pergunta, resposta, descarte):
    assert marcar("X", pergunta, resposta) == Marca("X", pergunta.tipo, descarte=descarte)
