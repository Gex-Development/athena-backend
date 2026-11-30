import re
import time
import unicodedata
from contextlib import suppress
from dataclasses import dataclass, field
from io import BytesIO

from pypdf import PageObject, PdfReader

from athena.conteudo.links import url_absoluta
from athena.conteudo.pagina import LeituraFalhou

MAX_PAGINAS = 400
MAX_TEXTO = 4_000_000
MAX_LINKS = 300
PRAZO = 25.0
ILEGIVEL = "O arquivo não é um PDF válido (ou está corrompido)."
COM_SENHA = "O PDF é protegido por senha e não pode ser lido."
LIGADURA = re.compile(r"/(f(?:_[fijlt])+)")
LETRAS_LIGADAS = {n: unicodedata.normalize("NFKC", chr(n)) for n in range(0xFB00, 0xFB07)}
LINHAS_VAZIAS = re.compile(r"\n{3,}")


@dataclass
class Documento:
    total: int
    paginas: list[str] = field(default_factory=list, repr=False)
    links: list[str] = field(default_factory=list, repr=False)
    texto_cortado: bool = False


def limpar_pagina(texto: str) -> str:
    limpo = unicodedata.normalize("NFC", texto.replace("\0", ""))
    limpo = LIGADURA.sub(lambda glifo: glifo[1].replace("_", ""), limpo).translate(LETRAS_LIGADAS)
    linhas = (" ".join(linha.split()) for linha in limpo.split("\n"))
    return LINHAS_VAZIAS.sub("\n\n", "\n".join(linhas)).strip()


def texto_da_pagina(pagina: PageObject) -> str:
    try:
        return limpar_pagina(pagina.extract_text())
    except Exception:
        return ""


def links_da_pagina(pagina: PageObject) -> list[str]:
    links = []
    with suppress(Exception):
        for anotacao in pagina.annotations or ():
            with suppress(Exception):
                acao = anotacao.get_object().get("/A")
                uri = acao.get_object().get("/URI") if acao else None
                if uri and (url := url_absoluta(str(uri))):
                    links.append(url)
    return links


def abrir(corpo: bytes) -> PdfReader:
    try:
        leitor = PdfReader(BytesIO(corpo))
        com_senha = leitor.is_encrypted and not leitor.decrypt("")
        if not com_senha:
            len(leitor.pages)
    except Exception:
        raise LeituraFalhou(ILEGIVEL) from None
    if com_senha:
        raise LeituraFalhou(COM_SENHA)
    return leitor


def ler_pdf(corpo: bytes, prazo: float = PRAZO) -> Documento:
    fim = time.monotonic() + prazo
    leitor = abrir(corpo)
    documento = Documento(len(leitor.pages))
    links: dict[str, None] = {}
    sobra = MAX_TEXTO
    for numero in range(min(documento.total, MAX_PAGINAS)):
        if sobra <= 0 or (documento.paginas and time.monotonic() > fim):
            break
        texto = texto_da_pagina(leitor.pages[numero])
        documento.texto_cortado = len(texto) > sobra
        documento.paginas.append(texto[:sobra])
        sobra -= len(texto)
        links |= dict.fromkeys(links_da_pagina(leitor.pages[numero]))
        leitor.resolved_objects.clear()
    documento.links = list(links)[:MAX_LINKS]
    return documento
