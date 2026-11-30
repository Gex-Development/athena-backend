import json
from collections.abc import Sequence
from functools import cache
from pathlib import Path

from athena.redator.briefing import Briefing
from athena.redator.conferencias import ORDEM, Problema
from athena.redator.fatos import dados_para_o_modelo

QUEBRAS_FORA_DO_JSON = {n: f"\\u{n:04x}" for n in (0x85, 0x2028, 0x2029)}
PROMPT = Path(__file__).with_name("redator.md")


@cache
def prompt() -> str:
    return PROMPT.read_text(encoding="utf-8").strip()


def montar_sistema(padroes: str, personalizacao: str | None) -> str:
    return "\n\n".join(
        [
            prompt(),
            "## Padrões GEX anexados (base obrigatória; prazos e políticas vêm daqui)",
            padroes,
            "## Personalização de quem assina (por cima do Padrão; nunca é fonte do produto)",
            (personalizacao or "").strip() or "(nenhuma)",
        ]
    )


def montar_pedido(briefing: Briefing) -> str:
    fatos = json.dumps(dados_para_o_modelo(briefing), ensure_ascii=False, indent=1)
    dados = fatos.translate(QUEBRAS_FORA_DO_JSON)
    primeiro, segundo = ORDEM["pt" if briefing.idioma == "pt" else "en"]
    return (
        f"BRIEFING (única fonte dos fatos do caso):\n```json\n{dados}\n```\n\n"
        "Escreva agora a resposta ao cliente do briefing: dois blocos ```resposta "
        f"({primeiro} primeiro, depois {segundo}), nada fora deles."
    )


def montar_correcao(problemas: Sequence[Problema]) -> str:
    lista = "\n- ".join(problema.detalhe for problema in problemas)
    return (
        f"CORREÇÃO OBRIGATÓRIA (sistema): o texto anterior tinha estes problemas:\n- {lista}\n"
        "Reescreva os dois blocos inteiros, corrigidos. Nada fora dos blocos."
    )
