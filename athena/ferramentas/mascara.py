import re
import unicodedata
from dataclasses import dataclass, replace

from athena.sensor.estado import EMAIL, TELEFONE

NOME_DO_CLIENTE = "[nome do cliente]"
SUFIXO = (
    r"street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|court|ct|highway|hwy|parkway"
    r"|pkwy|terrace|circle|cir|way|place|pl|trail|trl|loop|square|sq"
)
SOLTA = (
    r"(?!(?:my|the|a|an|to|and|or|but|of|for|from|with|by|at|on|in|no|not|it|its|their|your|i|we"
    r"|you|is|are|was|were|be|has|have|had|will|so|as|if|just|more|last|next|every|each|per)\s)"
)
ESTADOS = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ"
    "|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY"
)
ENDERECO = re.compile(
    rf"(?:(?<![\w#])\d{{1,6}}[a-z]?\s+(?:{SOLTA}[\w.'-]{{1,20}}\s+){{1,4}}?(?:{SUFIXO})\b\.?"
    r"|\b(?:rua|r\.|avenida|av\.?|travessa|alameda|rodovia|estrada)\s+[^,\n]{1,60}?,?\s*"
    r"(?:(?:n[º°o]?|n\.\s*[º°]|n[úu]m(?:ero)?|nro)\.?\s*:?\s*)?\d{1,6}\b)"
    r"(?:\s*[,-]?\s*(?:(?:apt|apartment|suite|ste|unit|bldg|floor|apto|ap|apartamento|bloco"
    r"|casa|sala|conjunto|cj|lote|quadra|andar)\b\.?\s*(?:n[º°o.]?\s*)?#?|#)\s*[\w-]+)*"
    r"|\bp\.?\s*o\.?\s*box\s+\d+"
    rf"|(?<!order )(?<!pedido )\b(?:{ESTADOS}),?\s+\d{{5}}(?:-\d{{4}})?\b"
    r"|\b\d{5}-\d{3}\b",
    re.IGNORECASE,
)
APRESENTACAO = re.compile(
    r"((?i:\b(?:my name is|my name's|meu nome [ée]|me chamo|mi nombre es|me llamo"
    r"|(?:full )?name[ \t]*:|nome(?: completo)?[ \t]*:))[ \t]*)"
    r"(?:\[[^\]\n]{1,30}\]|[^\W\d_][\w'’-]*)"
    r"(?:[ \t]+(?:(?:d[aeo]s?|e|van|von|der|del|la|di)[ \t]+)?(?-i:[A-ZÀ-ÖØ-Þ])[\w'’-]*){0,3}"
)
CADEIA = re.compile(r"\+?\d+(?:[\W_]+\d+)*")
GRUPO = re.compile(r"\d+")
LIGACAO = r"code|number|n[úu]mero|do[\W_]{1,5}cart[ãa]o|is|es|é|eh"
CVV = re.compile(
    r"(?<![^\W\d_])(c\.?v\.?[vc](?:2|[\W_]{1,5}2(?=[\W_]))?|cvn|csc|cid|security[\W_]{0,5}code"
    r"|c[óo]d(?:igo)?[\W_]{0,5}(?:de[\W_]{1,5})?seg(?:uran[çc]a|uridad)?)"
    rf"((?:[\W_]{{0,5}}(?:{LIGACAO})){{0,3}}[\W_]{{0,5}})\d{{3,4}}(?!\d)",
    re.IGNORECASE,
)
NOTA_FISCAL = (4,) * 11
RASTREIO_USPS = (4,) * 5 + (2,)
PREFIXOS = {13: ("4",), 14: ("30", "36", "38", "39"), 15: ("34", "37")}
PREFIXOS_LONGOS = ("2", "3", "4", "5", "6")
VALIDADES = ((2, 2), (2, 4), (1, 2), (1, 4), (4,), ())
PISO, PISO_COM_MAIS, NUNCA = 13, 16, 99


@dataclass(frozen=True)
class Cartao:
    fim: int
    final: str
    com_cvv: bool


def luhn(digitos: str) -> bool:
    soma = 0
    for posicao, digito in enumerate(reversed(digitos)):
        valor = int(digito) * (1 + posicao % 2)
        soma += valor - 9 if valor > 9 else valor
    return soma % 10 == 0


def _eh_cartao(digitos: str) -> bool:
    prefixos = PREFIXOS.get(len(digitos), PREFIXOS_LONGOS)
    return 13 <= len(digitos) <= 19 and digitos.startswith(prefixos) and luhn(digitos)


def _formato_de_cartao(tamanhos: list[int]) -> bool:
    if len(tamanhos) == 1 or tamanhos in ([4, 6, 4], [4, 6, 5]):
        return True
    if sum(tamanhos) == 16 and set(tamanhos) <= {4, 8}:
        return True
    return len(tamanhos) >= 4 and set(tamanhos[:-1]) == {4} and tamanhos[-1] <= 4


def _nota_fiscal(numero: str) -> bool:
    soma = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(numero[:-1])))
    return numero[20:22] in ("55", "65") and int(numero[-1]) == (11 - soma % 11) % 11 % 10


def _rastreio_usps(numero: str) -> bool:
    soma = sum(int(d) * (1 + 2 * (i % 2)) for i, d in enumerate(reversed(numero)))
    return numero[:2] in ("91", "92", "93", "94", "95") and soma % 10 == 0


DOCUMENTOS = ((NOTA_FISCAL, _nota_fiscal), (RASTREIO_USPS, _rastreio_usps))


def _pisos(cadeia: str, grupos: list[str]) -> list[int]:
    pisos = [PISO_COM_MAIS if cadeia.startswith("+") else PISO, *[PISO] * (len(grupos) - 1)]
    tamanhos = tuple(len(grupo) for grupo in grupos)
    for modelo, confere in DOCUMENTOS:
        for inicio in range(len(grupos) - len(modelo) + 1):
            fim = inicio + len(modelo)
            if tamanhos[inicio:fim] == modelo and confere("".join(grupos[inicio:fim])):
                pisos[inicio:fim] = [NUNCA] * len(modelo)
    return pisos


def _cartao_em(grupos: list[str], inicio: int, pisos: list[int]) -> Cartao | None:
    if inicio >= len(grupos) or pisos[inicio] == NUNCA:
        return None
    for corte in (16, 15):
        colado = grupos[inicio][:corte]
        if len(grupos[inicio]) - corte in (3, 4) and _eh_cartao(colado):
            return Cartao(inicio, colado[-4:], True)
    for fim in range(inicio, min(len(grupos), inicio + 5)):
        if pisos[fim] == NUNCA:
            break
        janela = grupos[inicio : fim + 1]
        digitos = "".join(janela)
        formato = _formato_de_cartao([len(grupo) for grupo in janela])
        if formato and len(digitos) >= pisos[inicio] and _eh_cartao(digitos):
            return Cartao(fim, digitos[-4:], False)
    return None


def _fim_do_cvv(grupos: list[str], inicio: int, pisos: list[int]) -> int | None:
    for validade in VALIDADES:
        fim = inicio + len(validade)
        if fim >= len(grupos) or len(grupos[fim]) not in (3, 4):
            continue
        if tuple(len(grupo) for grupo in grupos[inicio:fim]) != validade:
            continue
        if validade and not 1 <= int(grupos[inicio][:2]) <= 12:
            continue
        livre = NUNCA not in pisos[inicio : fim + 1]
        if livre and all(_cartao_em(grupos, i, pisos) is None for i in range(inicio, fim + 1)):
            return fim
    return None


def _com_codigo(grupos: list[str], cartao: Cartao, pisos: list[int]) -> Cartao:
    fim = None if cartao.com_cvv else _fim_do_cvv(grupos, cartao.fim + 1, pisos)
    return cartao if fim is None else Cartao(fim, cartao.final, True)


def _leitura(grupos: list[str], inicio: int, pisos: list[int]) -> Cartao | None:
    primeiro = _cartao_em(grupos, inicio, pisos)
    if primeiro is None:
        return None
    seguinte = _cartao_em(grupos, primeiro.fim + 1, pisos)
    coberto = alcance = primeiro.fim
    if seguinte is not None and len(grupos[seguinte.fim]) > 3:
        coberto = seguinte.fim
    leituras, posicao = [_com_codigo(grupos, primeiro, pisos)], inicio + 1
    while posicao <= alcance:
        outro = _cartao_em(grupos, posicao, pisos)
        if outro is not None and outro.fim > coberto:
            alcance = max(alcance, outro.fim)
            final = outro.final if len(grupos[outro.fim]) > 3 else ""
            leituras.append(_com_codigo(grupos, replace(outro, final=final), pisos))
        posicao += 1
    fim = max(leitura.fim for leitura in leituras)
    ultimas = [leitura for leitura in leituras if leitura.fim == fim]
    finais = {leitura.final for leitura in ultimas}
    final = finais.pop() if len(finais) == 1 else ""
    return Cartao(fim, final, any(leitura.com_cvv for leitura in ultimas))


def _mascarar_cadeia(achado: re.Match[str]) -> str:
    cadeia = achado.group()
    if len(cadeia) < PISO:
        return cadeia
    achados = list(GRUPO.finditer(cadeia))
    grupos = ["".join(str(int(digito)) for digito in a.group()) for a in achados]
    pisos = _pisos(cadeia, grupos)
    partes, escrito, posicao = [], 0, 0
    while posicao < len(grupos):
        cartao = _leitura(grupos, posicao, pisos)
        if cartao is None:
            posicao += 1
            continue
        partes.append(cadeia[escrito : achados[posicao].start()])
        final = f" final {cartao.final}" if cartao.final else ""
        partes.append(f"[cartão{final}]{' ***' if cartao.com_cvv else ''}")
        escrito, posicao = achados[cartao.fim].end(), cartao.fim + 1
    return "".join(partes) + cadeia[escrito:]


def mascarar(texto: str) -> str:
    sem_cartao = CADEIA.sub(_mascarar_cadeia, unicodedata.normalize("NFC", texto))
    return CVV.sub(r"\1\2***", sem_cartao)


DEIXAS_DE_NOME = (
    r"my name is|my name's|name is|i am|i'm|i’m|im|this is|it's|it is|signed|regards|thanks"
    r"|thank you|sincerely|cheers|best|hi|hello|hey|dear|meu nome é|meu nome e|me chamo|eu sou"
    r"|sou a|sou o|aqui é|olá|ola|oi|prezada|prezado|caro|cara|att|atenciosamente|obrigada"
    r"|obrigado|mi nombre es|me llamo|soy|hola|estimada|estimado|saludos|gracias|mr|mrs|ms|miss"
    r"|sr|sra|srta|dr|dra"
)


PARTICULAS = frozenset(
    {"da", "de", "do", "das", "dos", "e", "van", "von", "der", "del", "la", "di"}
)


DE_LUGAR = re.compile(r"\b(?i:from|in|at|near|em|no|na|desde|en|cerca de)[ \t]+$")
INICIO = re.compile(r"(?:\A|[.!?\n])[\s\"'“(]*\Z")
PALAVRAS_COMUNS = frozenset(
    re.findall(
        r"\w+",
        "will may might can could shall should would must june april august march january"
        " mark bill rose grace hope faith joy rich art pat sue iris summer dawn ray frank earl"
        " guy jack chase hunter page price wood young king brown green white black gray grey"
        " long love best good sky star rain river lake hill dean miles ward hall"
        " maio março abril junho julho agosto rosa luz paz flor cruz dias costa santos campos"
        " prado rocha pinto leite ramos reis rios matos neves vale mota branco preto lima"
        " oliveira pereira carvalho nogueira serra fonte mar sol cielo flores rey",
    )
)


def _qualquer(itens: list[str]) -> str:
    return "(?:" + "|".join(map(re.escape, sorted(set(itens), key=len, reverse=True))) + ")"


def sem_nome(texto: str, nome: str | None, marca: str = "[NAME]") -> str:
    if not nome or "@" in nome or any(letra.isdigit() for letra in nome):
        return texto
    nome, texto = unicodedata.normalize("NFC", nome), unicodedata.normalize("NFC", texto)
    partes = [p for p in re.split(r"[^\w']+", nome) if p and p[0].isalpha()]
    fortes = [p for p in partes if p.casefold() not in PARTICULAS]
    if not fortes:
        return texto
    fracas = [p for p in partes if p.casefold() in PARTICULAS]
    parte, meio = _qualquer(fortes), r"(?:[ \t]*-[ \t]*|[ \t]+)"
    entre = rf"(?:{meio}{_qualquer(fracas)})*" if fracas else ""
    trocas = [
        (rf"(?<!\w){parte}(?:{entre}{meio}{parte})+(?!\w)", lambda _: marca),
        (
            rf"(\b(?:{DEIXAS_DE_NOME})(?:[ \t]*[.,:\-][ \t]*|[ \t]+)){parte}(?!\w)",
            lambda achado: achado[1] + marca,
        ),
        (rf"(?<!\w){parte}(?='s\b)", lambda _: marca),
        (rf"(?m)^([ \t\-–—]*){parte}(?=[ \t.,!]*$)", lambda achado: achado[1] + marca),
    ]
    for padrao, troca in trocas:
        texto = re.sub(padrao, troca, texto, flags=re.IGNORECASE)

    def solta(achado: re.Match[str]) -> str:
        antes, parte = texto[max(0, achado.start() - 20) : achado.start()], achado[0]
        comum = parte.casefold() in PALAVRAS_COMUNS
        if DE_LUGAR.search(antes) or (comum and (parte.islower() or INICIO.search(antes))):
            return parte
        return marca

    return re.sub(rf"(?<!\w){_qualquer(fortes)}(?!\w)", solta, texto, flags=re.IGNORECASE)


def sem_contato(texto: str, nome: str | None = None, marca: str = "[NAME]") -> str:
    sem_email = sem_nome(EMAIL.sub("[e-mail]", texto), nome, marca)
    apresentado = APRESENTACAO.sub(lambda achado: achado[1] + marca, sem_email)
    sem_email = ENDERECO.sub("[endereço]", mascarar(apresentado))
    return TELEFONE.sub(
        lambda achado: achado[0] if sem_email[: achado.start()].endswith("#") else "[telefone]",
        sem_email,
    )
