import re
from collections.abc import Set
from decimal import Decimal

from athena.ferramentas.regras import VALOR_EM_DOLAR, ler_numero, limpar
from athena.redator.conferencias import TRATAMENTO
from athena.redator.identificadores import (
    CADEIA,
    MIN_CADEIA,
    MIN_NUMERO,
    digitos,
    grupos,
    sem_curto_do_fim,
    sem_identificadores,
)
from athena.redator.leitura import visivel
from athena.redator.promessa import DEVOLUCAO, normalizar, promete

MIN_FINAL = 4
NUMERO = r"(?:(?<![\w.,])[.,])?(?<!\d)(?<!\d[.,])\d++(?:[.,]\d++)*+"
ITEM_DE_LISTA = re.compile(r"(?m)^[ \t]*(\d{1,2})[.)][ \t]+")
FAIXA = rf"{NUMERO}(?:(?:[ \t]?(?:a|até|(?:up )?to)[ \t]?|[-/]){NUMERO})?"
COM_UNIDADE = re.compile(
    rf"\$[ \t]?{FAIXA}"
    rf"|{FAIXA}[ \t-]?(?:%|(?:(?:business|working|calendar)[ \t])?(?:dias?|days?|horas?|hours?|h"
    r"|semanas?|weeks?|m[eê]s(?:es)?|months?|anos?|years?|minutos?|minutes?|min|frascos?|bottles?"
    r"|potes?|unidades?|units?|caracteres|characters)\b)",
    re.I,
)
SEPARADO = re.compile(
    r"(?<!\d)(?:(?:19|20)\d\d-\d\d-\d\d|\d\d?([-./])\d\d?\1(?:19|20)\d\d|\d\d?:\d\d)(?!\d)"
    r"|(?<!\d)(?<!\d[.,])\d++(?:[.,]\d{3})*+[.,]\d\d(?![.,]?\d)"
    rf"|{COM_UNIDADE.pattern}",
    re.I,
)
LIGACAO = r" ?(?:a|até|e|ou|(?:up )?to|or|and|[-/&]) ?"
PERCENTUAL = re.compile(
    rf"((?:(?<!\$)(?<!\$ ){NUMERO}{LIGACAO}){{0,2}}{NUMERO})?[ -]{{0,3}}(?:[%\u066a]"
    r"|(?<![^\W\d_])(?:per[ -]?cent(?:s|age points?)?|por[ -]?cento|pct"
    r"|pontos? percentua(?:l|is))\b)|[\u2030\u2031]",
    re.I,
)
INICIO_DE_FRASE = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý])")
TAXA_DE_REPOSICAO = Decimal(20)
LETRAS_ATE_A_TAXA = 80
COM_NOME = (
    r"(?:(?:(?:restocking|administrati(?:ve|on)|admin)[ -])++(?:fees?|charges?|costs?)|restocking"
    r"|taxa(?: administrativa| de reposi[cç][aã]o(?: de estoque)?))\b"
)
ADJETIVO = r"\b(?:(?:standard|usual|regular|mandatory|full|whole|entire)[ -])*+"
SEM_NOME = r"(?:fees?|taxa)\b(?: padr[aã]o)?+"
TAXA_DEPOIS = re.compile(
    rf" ?\(?(?:de )?{ADJETIVO}(?:{COM_NOME}|{SEM_NOME}(?! (?:of|for|d[aeo]s?)\b))", re.I
)
TAXA_ANTES = re.compile(
    rf"(?:{ADJETIVO}{COM_NOME}|(?:^|(?<=[^\w ])|(?<=[^\w ] )|(?<=\ba )|(?<=\b(?:an|da|as) )"
    rf"|(?<=\b(?:the|our|uma) )|(?<=\b(?:this|that|your) )){ADJETIVO}{SEM_NOME})(?:[ (:=]"
    r"|, (?:which|que)\b|\b(?:is|of|at|equals?|equivalent|to|will be|the|an?|fixed"
    r"|exactly|é|de|em|uma?|fixa|será|fica|corresponde)\b)*$",
    re.I,
)
PERDAO = re.compile(
    r"\b(?:waiv|isen[tç]|abon|forgiv|perdo|cancel\w* (?:the|that|your) (?:20|\w+ fee)|remov"
    r"|(?:no|without|sem)(?: (?:the|any|an?|[ao]s?))? (?:20|fee|restocking|admin|taxa)"
    r"|n[aã]o (?:ser[aá] |vamos |vou )?cobr)|n(?:'t|ot) (?:be )?charg",
    re.I,
)
DESCONTO = (
    r"(?:(?:less|minus|after|with|subject|but|because|there|has|have|takes?|keep|menos|após|com|mas"
    r"|tem|há)\b|deduct|reflect|carr[iy]|incur|charg|appl[iy]|reduc|sujeit|descont|dedu[zç]|cobr"
    r"|aplic)"
)
DEVOLVIDA_ANTES = re.compile(
    rf"(?:{DEVOLUCAO.pattern}|\breturn)\w*:?(?:[ -]+(?!{DESCONTO})[\w'$.]+){{0,5}}[ (]*$", re.I
)
AUXILIAR = (
    r"(?:is|are|was|were|be|been|being|has|have|had|can|could|may|might|must|shall|should|will|would"
    r"|gets?|goes|to|also|now|just|\w+ly|already|soon|all|which|que|é|foi|era|ser|será|sido|est[aá]|vai"
    r"|pode(?:rá)?|deve(?:rá)?|fica(?:rá)?|sendo|já|também|agora|\w+mente)\b"
)
DEVOLVIDA_DEPOIS = re.compile(
    rf"(?:[ :)(-]|,(?= {AUXILIAR})|\b{AUXILIAR}|\b(?:of|the|your?)\b)*(?!covers?\b)(?:(?:off|free"
    rf"|zero|less|relief|rebate|return(?:ed)?)\b|reduc|gr[aá]tis|{DEVOLUCAO.pattern})",
    re.I,
)
FORMATO_DO_VALOR = {
    "EN-US": re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d\d)?"),
    "PT-BR": re.compile(r"(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d\d)?"),
}
FORMATO_DO_VALOR["espanhol"] = FORMATO_DO_VALOR["EN-US"]


def numeros_com_unidade(texto: str) -> str:
    return " ; ".join(a[0] for a in COM_UNIDADE.finditer(limpar(sem_identificadores(texto))))


def valor(numero: str) -> Decimal | str:
    lido = ler_numero(numero.lstrip("0"))
    return numero if lido is None else lido


def sem_lista(texto: str) -> str:
    vistos = {0}

    def trocar(achado: re.Match[str]) -> str:
        item = int(achado[1])
        if item - 1 not in vistos:
            return achado[0]
        vistos.add(item)
        return " "

    return ITEM_DE_LISTA.sub(trocar, texto)


def separar(texto: str) -> str:
    def partir(achado: re.Match[str]) -> str:
        longa = sem_curto_do_fim(achado[0])
        return f"{longa} ; {achado[0].removeprefix(longa)}"

    return CADEIA.sub(partir, SEPARADO.sub(r" ; \g<0> ; ", texto))


def e_longa(cadeia: str) -> bool:
    return len(digitos(cadeia)) >= MIN_CADEIA


def final_inteiro(cadeia: str) -> str:
    tem_grupo_grande = max(map(len, grupos(cadeia))) >= MIN_NUMERO
    return grupos(cadeia)[-1] if tem_grupo_grande else digitos(cadeia)


def numeros_soltos(texto: str) -> list[str]:
    sem_longas = CADEIA.sub(lambda a: " " if e_longa(a[0]) else a[0], separar(texto))
    return re.findall(NUMERO, sem_longas)


def numeros_sem_fonte(texto: str, fontes: str) -> list[str]:
    limpas = limpar(sem_identificadores(fontes))
    conhecidos = set(map(valor, numeros_soltos(limpas)))
    longas = [final_inteiro(c) for c in CADEIA.findall(separar(limpas)) if e_longa(c)]
    return [
        numero
        for numero in dict.fromkeys(numeros_soltos(sem_lista(limpar(sem_identificadores(texto)))))
        if valor(numero) not in conhecidos
        and not (len(numero) >= MIN_FINAL and any(longa.endswith(numero) for longa in longas))
    ]


def e_a_taxa(frase: str, inicio: int, fim: int) -> bool:
    perto = max(0, inicio - LETRAS_ATE_A_TAXA)
    antes, depois = TAXA_ANTES.search(frase, perto, inicio), TAXA_DEPOIS.match(frase, fim)
    if not antes and not depois:
        return False
    comeco, final = antes.start() if antes else inicio, depois.end() if depois else fim
    devolvida = DEVOLVIDA_ANTES.search(frase, perto, comeco) or DEVOLVIDA_DEPOIS.match(frase, final)
    return not devolvida


def percentuais_fora_da_oferta(
    texto: str, permitidos: Set[Decimal], descritivos: Set[Decimal] = frozenset()
) -> list[str]:
    fora: list[str] = []
    limpo = TRATAMENTO.sub(r"\1", normalizar(sem_identificadores(texto)))
    for frase in INICIO_DE_FRASE.split(limpo):
        achados = list(PERCENTUAL.finditer(frase))
        perdoada = PERDAO.search(frase)
        aceitos = permitidos | descritivos if achados and not promete(frase) else permitidos
        for achado in achados:
            lidos = re.findall(NUMERO, achado[1] or "")
            errados = [numero for numero in lidos if valor(numero) not in aceitos]
            taxa = {valor(numero) for numero in errados} == {TAXA_DE_REPOSICAO}
            if not lidos:
                fora.append(achado[0].strip(" -"))
            elif perdoada or not (taxa and e_a_taxa(frase, *achado.span())):
                fora += [f"{numero}%" for numero in errados]
    return list(dict.fromkeys(fora))


def valores_mal_formatados(bloco: str, idioma: str) -> list[str]:
    formato = FORMATO_DO_VALOR[idioma]
    achados = VALOR_EM_DOLAR.finditer(limpar(visivel(bloco)))
    numeros = dict.fromkeys(numero for achado in achados for numero in achado.group(1, 3, 5))
    return [n for n in numeros if n and not formato.fullmatch(n)]
