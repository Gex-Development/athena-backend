import re
import unicodedata
from itertools import islice

ANTES = 300
DEPOIS = 900
MENOR_ESPACO = 700
CORTE = "\n[…]\n"
SEM_ACENTO = {
    codigo: unicodedata.normalize("NFD", chr(codigo))[0]
    for codigo in (*range(0xC0, 0x250), *range(0x1E00, 0x1F00))
}
PALAVRA = re.compile(r"[^\W_](?:[^\s,;]*[^\W_])?")
VAZIA = re.compile(
    "de|da|do|das|dos|e|o|a|os|as|um|uma|em|no|na|para|por|com|que|the|of|and|to|in|for|is|on"
)


def dobrar(texto: str) -> str:
    return texto.translate(SEM_ACENTO).lower()


def termos_da_busca(busca: str) -> list[str]:
    termos = list(dict.fromkeys(PALAVRA.findall(dobrar(busca[:2_000]))))
    fortes = [t for t in termos if not VAZIA.fullmatch(t) and (len(t) > 1 or t.isdigit())]
    return (fortes or termos)[:12]


def ocorrencias(texto: str, termos: list[str]) -> tuple[int, int]:
    dobrado = dobrar(texto)
    contagens = [min(dobrado.count(termo), 50) for termo in termos]
    return sum(map(bool, contagens)), sum(contagens)


def faixas_com(texto: str, termos: list[str], espaco: int) -> list[tuple[int, int]]:
    dobrado = dobrar(texto)
    achados = [
        [achado.start() for achado in islice(re.finditer(re.escape(termo), dobrado), 40)]
        for termo in termos
    ]
    primeiros = [n for por_termo in achados for n in por_termo[:1]]
    demais = sorted(n for por_termo in achados for n in por_termo[1:])
    faixas: list[tuple[int, int]] = []
    for n in (*primeiros, *demais):
        if any(de <= n < ate for de, ate in faixas):
            continue
        de, ate = max(0, n - ANTES), min(len(texto), n + DEPOIS)
        if ate - de > espaco:
            if faixas:
                break
            ate = min(ate, de + max(200, espaco))
        faixas.append((de, ate))
        espaco -= ate - de
    juntas: list[tuple[int, int]] = []
    for de, ate in sorted(faixas):
        if juntas and de <= juntas[-1][1]:
            juntas[-1] = (juntas[-1][0], max(ate, juntas[-1][1]))
        else:
            juntas.append((de, ate))
    return juntas
