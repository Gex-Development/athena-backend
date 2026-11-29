from sqlalchemy import Engine, text

from athena.sensor.faixas import Cortes

FOLGA = 1e-6
LER = text(
    "SELECT pergunta, alto, baixo FROM athena.cortes "
    "WHERE certificada_em <= (now() AT TIME ZONE 'UTC')::date"
)


def saturar(alto: float, baixo: float) -> Cortes:
    alto = min(max(alto, 2 * FOLGA), 1 - FOLGA)
    return Cortes(alto=alto, baixo=min(max(baixo, FOLGA), alto - FOLGA))


def certificados(engine: Engine) -> dict[str, Cortes]:
    with engine.connect() as conexao:
        linhas = conexao.execute(LER).all()
    return {linha.pergunta: saturar(float(linha.alto), float(linha.baixo)) for linha in linhas}
