import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from athena.redator.dinheiro import LETRAS_DA_CITACAO, frases
from athena.redator.numeros import LIGACAO, NUMERO, valor
from athena.redator.promessa import ESPACOS, cita_o_cliente, promete

UTEIS = r"business|working|[uú]teis"
MAIS = r"calendar|natural|consecutive|full|whole|entire|complete|additional|(?:o[ru] )?m(?:ore|ais)"
UNIDADES = {
    "dia": r"dias?|days?|d",
    "hora": r"horas?|hours?|hrs?|h",
    "semana": r"semanas?|weeks?|wks?",
    "mês": r"m[eê]s(?:es)?|months?",
    "ano": r"anos?|years?",
    "minuto": r"minutos?|minutes?|mins?",
}
NOMES = "|".join(f"(?P<{nome}>{escrita})" for nome, escrita in UNIDADES.items())
PRAZO = re.compile(
    rf"(?P<de>{NUMERO})(?:{LIGACAO}(?P<ate>{NUMERO}))?(?:st|nd|rd|th|[oa°])?"
    rf"(?:\s?\([^()\n]{{1,40}}\))?[\s+)\"'-]{{0,4}}(?:(?:(?P<antes>{UTEIS})|{MAIS})[\s-]){{0,3}}"
    rf"(?:{NOMES})\b(?P<depois>[\s(-]{{1,3}}(?:{UTEIS})\b)?",
    re.I,
)


@dataclass(frozen=True)
class Prazo:
    numero: Decimal | str
    unidade: str
    uteis: bool
    inicio: int = field(compare=False)
    escrito: str = field(compare=False, repr=False)


def ler_prazos(frase: str) -> Iterator[Prazo]:
    for achado in PRAZO.finditer(frase):
        unidade = next(nome for nome in UNIDADES if achado[nome])
        uteis = bool(achado["antes"] or achado["depois"])
        for numero in filter(None, (achado["de"], achado["ate"])):
            yield Prazo(valor(numero), unidade, uteis, achado.start(), " ".join(achado[0].split()))


def frases_juntas(dito: str) -> list[str]:
    return [ESPACOS.sub(lambda a: " " if a[0].count("\n") < 2 else "\n\n", f) for f in frases(dito)]


def prazos(texto: str) -> set[Prazo]:
    return {prazo for frase in frases_juntas(texto) for prazo in ler_prazos(frase)}


def reconhecido(frase: str, inicio: int) -> bool:
    corte = max(0, inicio - LETRAS_DA_CITACAO)
    return cita_o_cliente(frase[corte : inicio + LETRAS_DA_CITACAO], inicio - corte)


def prazos_sem_fonte(texto: str, fontes: str, do_cliente: str) -> list[str]:
    nossos, dele = prazos(fontes), prazos(do_cliente)
    fora: list[str] = []
    for frase in frases_juntas(texto):
        dela = [prazo for prazo in ler_prazos(frase) if prazo not in nossos]
        aceitos = dele if dela and not promete(frase) else set()
        fora += [
            prazo.escrito
            for prazo in dela
            if prazo not in aceitos or not reconhecido(frase, prazo.inicio)
        ]
    return list(dict.fromkeys(fora))
