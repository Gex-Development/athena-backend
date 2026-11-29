import re
import unicodedata

TRAVESSAO = re.compile(" ?[\u2014\u2015] ?")
OUTROS_TRACOS = "\u02d7\u2043\u2212\u23af\u2500\u2796"
INVISIVEL = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u2800\ufe00-\ufe0f\ufff0-\ufff8"
    "\U000e0000-\U000e0fff]"
)


def trocar(caractere: str) -> str:
    categoria = unicodedata.category(caractere)
    if categoria == "Pd" or caractere in OUTROS_TRACOS:
        return "-"
    if categoria in ("Cc", "Cf") and caractere not in "\n\t\r":
        return ""
    return str(unicodedata.decimal(caractere, caractere))


def visivel(texto: str) -> str:
    composto = INVISIVEL.sub("", unicodedata.normalize("NFKC", texto))
    return "".join(map(trocar, TRAVESSAO.sub(" - ", composto)))
