from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from athena.eventos import leva
from tests import test_eventos, test_medidas

engine, evento = test_eventos.engine, test_medidas.evento
AGORA = datetime(2026, 12, 3, 12, tzinfo=UTC)
SEMANA = datetime(2026, 11, 23, tzinfo=UTC)


@test_eventos.precisa_banco
def test_leva_traz_a_ultima_leitura_incerta_de_cada_conversa_e_o_percentual_por_semana(
    engine, monkeypatch, capsys
):
    monkeypatch.setattr(leva, "get_engine", lambda: engine)
    monkeypatch.setattr(leva, "get_settings", lambda: SimpleNamespace(eventos_retencao_dias=180))
    hora, dia = timedelta(hours=1), timedelta(days=1)
    evento(engine, SEMANA, "classificada", 10, confianca="a_confirmar", provavel="rastreio")
    evento(engine, SEMANA + 2 * dia, "classificada", 10, confianca="indefinido", provavel=None)
    evento(engine, SEMANA + hora, "classificada", 11, confianca="a_confirmar", provavel="saude")
    evento(engine, SEMANA + dia, "classificada", 11, confianca="alta", motivo="saude")
    evento(engine, SEMANA + dia, "classificada", 12, confianca="alta", motivo="rastreio")
    evento(engine, SEMANA + dia, "classificada", 13)
    evento(engine, SEMANA + dia, "passo", 14, confianca="a_confirmar")
    evento(engine, SEMANA + 7 * dia, "classificada", 15, confianca="a_confirmar")
    evento(engine, SEMANA - hora, "classificada", 20, confianca="a_confirmar", provavel="saude")
    evento(engine, SEMANA - dia, "classificada", 21, confianca="alta", motivo="saude")

    assert leva.principal(["--semanas", "3"], AGORA) == 0

    saida = capsys.readouterr()
    assert saida.out.splitlines() == [
        ",".join(leva.COLUNAS),
        "2026-11-23,10,2026-11-25T00:00:00+00:00,indefinido,,,2,",
        "2026-11-23,11,2026-11-23T01:00:00+00:00,a_confirmar,saude,,1,",
    ]
    assert saida.err.splitlines()[1:] == [
        "2026-11-09  0  0  sem leitura  0",
        "2026-11-16  2  1  50.0%  0",
        "2026-11-23  5  3  60.0%  1",
        "Leva da semana de 2026-11-23: 2 conversa(s) com leitura incerta",
    ]
    assert leva.principal(["--semana", "2026-12-07"], AGORA) == 1
    assert capsys.readouterr().out == ""
