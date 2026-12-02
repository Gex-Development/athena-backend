import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from athena.ferramentas.regras import limpar
from athena.redator.identificadores import sem_identificadores
from athena.redator.leitura import visivel

Idioma = Literal["en", "pt", "es"]
ORDEM: dict[Idioma, tuple[str, str]] = {
    "en": ("EN-US", "PT-BR"),
    "pt": ("PT-BR", "EN-US"),
    "es": ("espanhol", "PT-BR"),
}
CERCA = re.compile(r"```([^\n]*)")
ROTULO = r"(?:en(?:-us)?|pt(?:-br)?)"
ABERTURA = re.compile(rf"resposta(?:\s*\({ROTULO}\)|\s+{ROTULO})?", re.I)
LINHAS_VAZIAS = re.compile(r"\A(?:[^\S\n]*\n)+")
OUTRO_ALFABETO = re.compile("[\u0400-\u1cff\u3040-\ud7a3]")
ASPAS = re.compile('["\u201c][^"\u201c\u201d\n]*["\u201d]')
MARCAS_DO_IDIOMA = {
    "EN-US": re.compile(
        r"\b(?:the|to|you|your|and|of|for|is|are|we|with|this|that|my|please|i|it|our|have|will|hi"
        r"|hello|mr|mrs|ms|no|order|refund|today|reply)\b",
        re.I,
    ),
    "PT-BR": re.compile(
        r"\b(?:que|para|se|de|em|por|com|seu|sua|você|não|os|uma?|da|na|no|ao|está|(?-i:[Ee]u)|oi|olá"
        r"|é|sr|sra|pedido|hoje|respond[ae]|reembols\w+)\b",
        re.I,
    ),
    "espanhol": re.compile(
        r"\b(?:que|para|se|de|en|por|con|su|sus|usted|no|los?|las?|el|una?|del|y|es|está|hola|sra?"
        r"|pedido|hoy|pero|gracias|respond[ae]|reembols\w+)\b|[ñ¿¡]",
        re.I,
    ),
}
TRATAMENTO = re.compile(r"\b(Mr|Mrs|Ms|Dr|Dra|Sr|Sra|Srta)\.", re.I)
FIM_DE_FRASE = re.compile(r"(?<=[.!?])\s+|\n+")
PALAVRAS_POR_MARCA = 20
MARCAS_PARA_ACUSAR = 3


@dataclass(frozen=True)
class Problema:
    codigo: Literal["formato", "prazo", "numero", "identificador", "oferta", "checagem", "cortado"]
    detalhe: str = field(repr=False)


def ler_blocos(texto: str) -> list[str]:
    partes = CERCA.split(texto.replace("\r\n", "\n"))
    rotulos = [rotulo.strip() for rotulo in partes[1::2]]
    abertos, fechos = rotulos[::2], rotulos[1::2]
    certos = all(ABERTURA.fullmatch(rotulo) for rotulo in abertos) and not any(fechos)
    if len(abertos) != len(fechos) or not certos:
        return []
    return [LINHAS_VAZIAS.sub("", bloco).rstrip() for bloco in partes[2::4]]


def tem_letra(texto: str) -> bool:
    return any(map(str.isalpha, texto))


def contar_marcas(texto: str) -> dict[str, int]:
    return {idioma: len(marca.findall(texto)) for idioma, marca in MARCAS_DO_IDIOMA.items()}


def no_idioma(texto: str, esperado: str) -> bool:
    limpo = limpar(sem_identificadores(texto))
    marcas = contar_marcas(limpo)
    palavras = sum(map(tem_letra, limpo.split()))
    poucas = palavras >= PALAVRAS_POR_MARCA and marcas[esperado] * PALAVRAS_POR_MARCA < palavras
    if poucas or marcas[esperado] < max(marcas.values()) or OUTRO_ALFABETO.search(limpo):
        return False
    frases = FIM_DE_FRASE.split(TRATAMENTO.sub(r"\1", ASPAS.sub(" ", limpo)))
    por_frase = map(contar_marcas, frases)
    return all(max(m.values()) - m[esperado] < MARCAS_PARA_ACUSAR for m in por_frase)


def conferir_formato(blocos: Sequence[str], idioma: Idioma) -> list[Problema]:
    ordem = ORDEM[idioma]
    if len(blocos) != 2 or not all(tem_letra(visivel(bloco)) for bloco in blocos):
        return [
            Problema(
                "formato",
                f"Formato: são exatamente DOIS blocos ```resposta com texto ({ordem[0]} e "
                f"{ordem[1]}), cada um aberto e fechado uma vez, sem nada fora deles.",
            )
        ]
    return [
        Problema("formato", f"Idioma: o {posicao} bloco precisa estar inteiro em {esperado}.")
        for posicao, bloco, esperado in zip(("primeiro", "segundo"), blocos, ordem, strict=True)
        if not no_idioma(bloco, esperado)
    ]
