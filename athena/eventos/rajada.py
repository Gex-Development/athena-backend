from datetime import UTC, datetime

from sqlalchemy import Engine, text

from athena.config.settings import Settings
from athena.eventos.medidas import inicio_do_dia_utc
from athena.ferramentas.regras import JANELA_DE_CONVERSAS, rajada_de_conversas

ABERTAS = text(
    "SELECT e.conversa_id, min(e.em_utc) AS primeira FROM athena.eventos e "
    "WHERE e.em_utc >= :inicio AND e.dados->>'contato' = :contato "
    "AND e.conversa_id IS NOT NULL GROUP BY e.conversa_id "
    "HAVING NOT EXISTS (SELECT 1 FROM athena.eventos a "
    "WHERE a.conversa_id = e.conversa_id AND a.em_utc < :inicio)"
)
ANTIGA = text(
    "SELECT EXISTS (SELECT 1 FROM athena.eventos "
    "WHERE conversa_id = :conversa AND em_utc < :inicio)"
)


def contato_em_rajada(
    engine: Engine, settings: Settings, contato_id: int, conversa_id: int
) -> bool:
    agora = datetime.now(UTC)
    inicio = min(inicio_do_dia_utc(agora), agora - JANELA_DE_CONVERSAS)
    with engine.connect() as conexao:
        if conexao.execute(ANTIGA, {"conversa": conversa_id, "inicio": inicio}).scalar_one():
            return False
        linhas = conexao.execute(ABERTAS, {"contato": str(contato_id), "inicio": inicio}).all()
    abertas = {linha.conversa_id: linha.primeira for linha in linhas}
    limites = settings.rajada_conversas_hora, settings.rajada_conversas_dia
    return rajada_de_conversas(conversa_id, agora, abertas, *limites)
