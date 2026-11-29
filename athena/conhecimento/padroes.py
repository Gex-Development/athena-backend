import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ARQUIVO = Path(__file__).with_name("padroes-gex.md")
TITULO = re.compile(r"(#{1,3})\s+(\S.*)")
CERCA = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})(.*)")
DIRETRIZES = "Diretrizes de atendimento"
DOCUMENTO = re.compile(r"Documento \d+")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
MARCACAO = re.compile(r"[*`#\ufe0e\ufe0f]|~~|(?<!\w)_+|_+(?!\w)")
ENFEITES = frozenset({"So", "Sk", "Cf", "Me"})


@dataclass(frozen=True)
class Secao:
    titulo: str
    texto: str


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower()


def limpar_titulo(titulo: str) -> str:
    sem_marcacao = MARCACAO.sub("", LINK.sub(r"\1", titulo))
    letras = (c for c in sem_marcacao if unicodedata.category(c) not in ENFEITES)
    return " ".join("".join(letras).split())


def dividir(markdown: str) -> tuple[Secao, ...]:
    partes: list[tuple[str, list[str]]] = []
    nas_diretrizes, documento, cerca = False, "", ""
    for linha in markdown.splitlines():
        marca = CERCA.match(linha)
        if marca and (not cerca or (marca[1].startswith(cerca) and not marca[2].strip())):
            cerca = "" if cerca else marca[1]
        achado = None if cerca else TITULO.fullmatch(linha)
        if achado and len(achado[1]) == 1:
            continue
        titulo = limpar_titulo(achado[2]) if achado else ""
        if not titulo:
            if partes:
                partes[-1][1].append(linha)
            continue
        nas_diretrizes = nas_diretrizes or titulo.startswith(DIRETRIZES)
        novo_documento = DOCUMENTO.match(titulo) if nas_diretrizes else None
        if novo_documento:
            documento = novo_documento[0]
            titulo = f"Diretrizes · {titulo}"
        elif documento:
            titulo = f"Diretrizes · {documento} · {titulo}"
        partes.append((titulo, [linha]))
    return tuple(
        Secao(titulo, "\n".join(linhas).strip())
        for titulo, linhas in partes
        if "".join(linhas[1:]).strip()
    )


@cache
def secoes_dos_padroes() -> tuple[Secao, ...]:
    return dividir(ARQUIVO.read_text(encoding="utf-8"))
