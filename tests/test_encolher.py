import pytest

from athena.ia.openrouter import ErroEstadoGrande, ErroModelo, ErroSemSaldo
from athena.sensor import encolher


def estado(total: int) -> dict:
    conversa = [
        {"i": i + 1, "from": "customer", "t": f"t{i}", "text": "x" * 3000} for i in range(total)
    ]
    conversa[-1]["target"] = True
    return {
        "channel": "email",
        "conversation": conversa,
        "order_summary": {"identified": True, "orders": list(range(total))},
    }


def simular(monkeypatch, *respostas):
    fila, vistos = list(respostas), []

    def decidir(visto, _perguntas, **_):
        vistos.append(visto)
        proxima = fila.pop(0)
        if isinstance(proxima, Exception):
            raise proxima
        return proxima

    monkeypatch.setattr(encolher, "decidir", decidir)
    return vistos


def test_conversa_que_cabe_vai_inteira(monkeypatch):
    original = estado(60)
    vistos = simular(monkeypatch, "leitura")

    assert encolher.decidir_com_corte(original, {}, chave="k") == "leitura"
    assert vistos == [original]


def test_encolhe_em_tres_niveis_e_mantem_a_mensagem_alvo(monkeypatch):
    original = estado(60)
    vistos = simular(monkeypatch, *[ErroEstadoGrande("x")] * 3, "leitura")

    assert encolher.decidir_com_corte(original, {}, chave="k") == "leitura"
    assert [len(v["conversation"]) for v in vistos] == [60, 41, 21, 11]
    assert [len(v["conversation"][0]["text"]) for v in vistos] == [3000, 2000, 1000, 600]
    assert all(v["conversation"][-1]["target"] for v in vistos)
    assert vistos[3]["conversation"][5]["text"] == (
        "[50 messages omitted from the middle of this case]"
    )
    assert vistos[3]["order_summary"]["orders"] == [*range(10), "[50 more omitted]"]
    assert vistos[3]["order_summary"]["identified"] is True
    assert len(original["conversation"]) == 60


def test_se_nem_o_menor_cabe_o_erro_sobe(monkeypatch):
    vistos = simular(monkeypatch, *[ErroEstadoGrande("x")] * 4)

    with pytest.raises(ErroEstadoGrande):
        encolher.decidir_com_corte(estado(60), {}, chave="k")
    assert len(vistos) == 4


@pytest.mark.parametrize("erro", [ErroModelo("x"), ErroSemSaldo("x")])
def test_outro_erro_nao_encolhe(monkeypatch, erro):
    vistos = simular(monkeypatch, erro)

    with pytest.raises(type(erro)):
        encolher.decidir_com_corte(estado(3), {}, chave="k")
    assert len(vistos) == 1
