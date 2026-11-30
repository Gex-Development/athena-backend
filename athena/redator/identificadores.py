import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

from athena.identificacao.janela import normalizar_codigo
from athena.redator.leitura import visivel
from athena.sensor import estado

MIN_NUMERO = 5
MIN_CADEIA = 10
EMAIL = re.compile(rf"(?<![\w.+-]){estado.EMAIL.pattern}")
FORA_DO_LINK = "\\s<>\"')\\]\u201c\u201d\u2019"
LINK_ESCRITO = rf"(?:https?://|(?<![^\W_])www\.)[^{FORA_DO_LINK}]+"
FINAL_DE_SITE = "com|net|org|shop|store|site|online|info|biz|io|co|xyz|app|br"
FINAL_QUALQUER = r"(?:xn--[\w-]+|[^\W\d_]{2,})"
DOMINIO = (
    rf"(?<![\w-])(?<![\w-]\.)(?:[\w-]+\.)+(?:(?:{FINAL_DE_SITE})(?![^\W_])"
    rf"(?:[\w.-]*\.{FINAL_QUALQUER})?|{FINAL_QUALQUER}(?=/|[?#]\w|:[0-9]))"
    rf"(?:(?:[/?#]|:[0-9])[^{FORA_DO_LINK}]*)?"
)
CODIGO = (
    r"(?<![A-Za-z0-9])(?:(?=[A-Za-z]*[0-9])(?=[0-9]*[A-Za-z])"
    r"(?![0-9]+[A-Z]*[a-z][A-Za-z]*(?![A-Za-z0-9]))[A-Za-z0-9]{6,}|A[A-Z0-9]{2}Z[A-Z0-9]{4})"
    r"(?![A-Za-z0-9])(?:-[A-Za-z][0-9]+(?![A-Za-z0-9]))?"
)
IDENTIFICADOR = re.compile(
    rf"(?P<link>(?i:{LINK_ESCRITO}))|(?P<email>{EMAIL.pattern})|(?P<dominio>(?i:{DOMINIO}))"
    rf"|(?P<codigo>{CODIGO})"
)
NUMERO_LONGO = re.compile(r"\d{5,}", re.ASCII)
CADEIA = re.compile(r"(?<!\d)\+?\(?\d[\d ().-]{8,}\d", re.ASCII)
CURTO_DO_FIM = re.compile(r"(?:\. | - | \(|\) )\(?(?:\d{1,4}|\d\d? ?- ?\d\d?)\Z", re.ASCII)
PREFIXO_DO_LINK = re.compile(r"^(?:https?://)?(?:www\.)?", re.I)


def grupos(cadeia: str) -> list[str]:
    return re.findall("[0-9]+", cadeia)


def digitos(cadeia: str) -> str:
    return "".join(grupos(cadeia))


def sem_curto_do_fim(cadeia: str) -> str:
    return CURTO_DO_FIM.sub("", cadeia)


def numero_citado(cadeia: str) -> str:
    sem_fim = sem_curto_do_fim(cadeia)
    inteiro = len(digitos(sem_fim)) >= MIN_CADEIA or len(grupos(sem_fim)[-1]) >= MIN_NUMERO
    return digitos(sem_fim if inteiro else cadeia)


@dataclass(frozen=True)
class Identificadores:
    emails: frozenset[str] = field(repr=False)
    links: frozenset[str] = field(repr=False)
    codigos: frozenset[str] = field(repr=False)
    numeros: frozenset[str] = field(repr=False)
    cadeias: frozenset[str] = field(repr=False)

    @cached_property
    def inteiros(self) -> frozenset[str]:
        return self.numeros | {digitos(c) for c in self.cadeias}

    @cached_property
    def longos(self) -> list[str]:
        juntas = [digitos(c) for c in self.cadeias if min(map(len, grupos(c))) < MIN_NUMERO]
        return juntas + [n for n in self.numeros if len(n) >= MIN_CADEIA]

    def tem_numero(self, numero: str) -> bool:
        return numero in self.inteiros or any(numero in longo for longo in self.longos)

    def tem_cadeia(self, cadeia: str) -> bool:
        cortada = sem_curto_do_fim(cadeia)
        inteira, sem_fim = digitos(cadeia), digitos(cortada)
        return (
            self.tem_numero(inteira)
            or all(len(g) >= MIN_NUMERO and self.tem_numero(g) for g in grupos(cortada))
            or (sem_fim != inteira and self.termina_com(sem_fim))
        )

    def termina_com(self, numero: str) -> bool:
        return numero in self.inteiros or any(longo.endswith(numero) for longo in self.longos)


def normalizar_link(link: str) -> str:
    limpo = PREFIXO_DO_LINK.sub("", link.strip("_-").rstrip(".,;:!?*/_`~|"))
    site, *resto = re.split("(?=[/?#])", limpo, maxsplit=1)
    return site.lower() + "".join(resto)


def sem_identificadores(texto: str) -> str:
    return IDENTIFICADOR.sub(" ", visivel(texto))


def sem_codigos(texto: str) -> str:
    return IDENTIFICADOR.sub(lambda a: " " if a["codigo"] else a[0], visivel(texto))


def extrair(texto: str) -> Identificadores:
    achados: defaultdict[str | None, list[str]] = defaultdict(list)
    for achado in IDENTIFICADOR.finditer(visivel(texto)):
        achados[achado.lastgroup].append(achado[0])
    resto = sem_identificadores(texto)
    return Identificadores(
        emails=frozenset(email.lower().strip("._-") for email in achados["email"]),
        links=frozenset(normalizar_link(li) for li in achados["link"] + achados["dominio"]),
        codigos=frozenset(normalizar_codigo(codigo) for codigo in achados["codigo"]),
        numeros=frozenset(NUMERO_LONGO.findall(resto)),
        cadeias=frozenset(c for c in CADEIA.findall(resto) if len(digitos(c)) >= MIN_CADEIA),
    )


def com_links_abertos(texto: str) -> str:
    achados = IDENTIFICADOR.finditer(visivel(texto))
    links = [a[0] for a in achados if a.lastgroup in ("link", "dominio")]
    return "\n".join([texto, *(re.sub(r"[^\w-]+", "\n", link) for link in links)])


def identificadores_sem_fonte(texto: str, fontes: str, fontes_de_link: str) -> list[str]:
    citados, vistos = extrair(texto), extrair(com_links_abertos(fontes))
    return sorted(
        {
            *(citados.emails - vistos.emails),
            *(citados.links - extrair(fontes_de_link).links),
            *(citados.codigos - vistos.codigos),
            *(n for n in citados.numeros if not vistos.tem_numero(n)),
            *(numero_citado(c) for c in citados.cadeias if not vistos.tem_cadeia(c)),
        }
    )
