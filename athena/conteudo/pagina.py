import codecs
import re
import unicodedata
from dataclasses import dataclass, field
from itertools import islice

from athena.conteudo.links import Link, cortar_fim, link_simples, url_absoluta

MAX_TEXTO = 200_000
MAX_LINKS = 400
CHARSET = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE | re.ASCII)
META_CHARSET = re.compile(r"<meta[^>]{0,200}charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE)
COMO_NO_NAVEGADOR = {"iso-8859-1": "cp1252", "latin1": "cp1252", "us-ascii": "cp1252"}
CHARSET_INVALIDO = (LookupError, UnicodeError)
URL_NO_TEXTO = re.compile(r"https?://[^\s\"'<>]{4,2000}")


class LeituraFalhou(Exception):
    pass


@dataclass
class Pagina:
    titulo: str = field(default="", repr=False)
    descricao: str = field(default="", repr=False)
    blocos: list[str] = field(default_factory=list, repr=False)
    links: list[Link] = field(default_factory=list, repr=False)
    botoes_sem_link: list[str] = field(default_factory=list, repr=False)
    links_cortados: bool = False
    texto_incompleto: bool = False
    montada_por_js: bool = False


def limpar(texto: str) -> str:
    return unicodedata.normalize("NFC", " ".join(texto.split()))


def decodificar(corpo: bytes, tipo: str = "") -> str:
    achado = CHARSET.search(tipo[:300])
    if not achado and not corpo.startswith(codecs.BOM_UTF8):
        achado = META_CHARSET.search(corpo[:4096].decode("latin-1"))
    charset = achado[1].lower() if achado else "utf-8"
    try:
        texto = corpo.decode(COMO_NO_NAVEGADOR.get(charset, charset), "replace")
    except CHARSET_INVALIDO:
        texto = corpo.decode("utf-8", "replace")
    return texto.removeprefix("﻿").replace("\0", "")


def ler_texto_simples(texto: str) -> Pagina:
    pagina = Pagina()
    sobra = MAX_TEXTO
    for linha in filter(None, map(limpar, texto.split("\n"))):
        if len(linha) > sobra:
            pagina.texto_incompleto = True
        if sobra <= 0:
            break
        pagina.blocos.append(linha[:sobra])
        sobra -= len(linha) + 1
    achadas = islice((m[0] for m in URL_NO_TEXTO.finditer(texto)), MAX_LINKS)
    urls = dict.fromkeys(url_absoluta(cortar_fim(url)) for url in achadas)
    pagina.links = [link_simples(url) for url in urls if url]
    return pagina
