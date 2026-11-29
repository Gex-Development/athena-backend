from collections.abc import Mapping

from athena.planilhas.falhas import DESCONHECIDO, motivo_valido


def motivo_do_corpo(dados: object) -> str:
    erro = dados.get("error") if isinstance(dados, Mapping) else None
    candidatos = [erro]
    if isinstance(erro, dict):
        listas = [v for v in (erro.get("details"), erro.get("errors")) if isinstance(v, list)]
        itens = [item for lista in listas for item in lista if isinstance(item, dict)]
        candidatos = [item.get("reason") for item in itens] + [erro.get("status")]
    return next(filter(motivo_valido, candidatos), DESCONHECIDO)
