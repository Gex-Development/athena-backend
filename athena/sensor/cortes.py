from collections.abc import Mapping

from sqlalchemy import Engine, text

from athena.sensor.catalogo import Pergunta
from athena.sensor.faixas import Cortes

FOLGA = 1e-6
LER = text(
    "SELECT pergunta, alto, baixo, assinatura FROM athena.cortes "
    "WHERE certificada_em <= (now() AT TIME ZONE 'UTC')::date"
)


def saturar(alto: float, baixo: float) -> Cortes:
    alto = min(max(alto, 2 * FOLGA), 1 - FOLGA)
    return Cortes(alto=alto, baixo=min(max(baixo, FOLGA), alto - FOLGA))


def certificados(engine: Engine, perguntas: Mapping[str, Pergunta]) -> dict[str, Cortes]:
    atuais = {codigo: pergunta.assinatura() for codigo, pergunta in perguntas.items()}
    with engine.connect() as conexao:
        linhas = conexao.execute(LER).all()
    return {
        linha.pergunta: saturar(float(linha.alto), float(linha.baixo))
        for linha in linhas
        if linha.assinatura and linha.assinatura == atuais.get(linha.pergunta)
    }
