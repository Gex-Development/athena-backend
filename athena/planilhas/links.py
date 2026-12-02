import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MAX_URL = 2_000
MAX_CELULA = 8_000
MAX_LINKS = 20
MAX_ROTULO = 160
URL_NO_TEXTO = re.compile(r"https?://[^\s\"'<>]{4,2000}", re.IGNORECASE)
CONTROLES = re.compile(r"[\x00-\x1f]")
CHECKOUTS = (
    "clickbank.net|buygoods.com|digistore24.com|cartpanda.com|mycartpanda.com|hotmart.com|"
    "kiwify.com.br|paypal.com|checkout.stripe.com|buy.stripe.com|samcart.com|thrivecart.com|"
    "eduzz.com|monetizze.com.br|braip.com|perfectpay.com.br|ticto.app|kirvano.com|yampi.com.br|"
    "mercadopago.com|mercadopago.com.br|pagseguro.uol.com.br|gumroad.com|paddle.com|"
    "2checkout.com|fastspring.com|checkoutchamp.com|konnektive.com|sticky.io|centerpag.com|"
    "pagamerican.app"
)
SITE_DE_CHECKOUT = re.compile(rf"(?:.+\.)?(?:{CHECKOUTS.replace('.', r'\.')})")
CAMINHO_DE_CHECKOUT = re.compile(
    r"/(checkouts?|order-?form|cart|carrinho|comprar|pagamento|payment)(/|$)", re.IGNORECASE
)


@dataclass(frozen=True)
class Link:
    coluna: int
    url: str = field(repr=False)
    texto: str = field(repr=False)
    tipo: str = ""


def chave_da_url(url: str) -> str | None:
    if url.lower().startswith("mailto:"):
        return url
    try:
        partes = urlsplit(url)
        host = partes.hostname
    except ValueError:
        return None
    if partes.scheme not in ("http", "https") or not host:
        return None
    caminho = partes.path if partes.query else partes.path.removesuffix("/")
    return urlunsplit((partes.scheme, partes.netloc.lower(), caminho, partes.query, ""))


def e_checkout(url: str) -> bool:
    if not (chave := chave_da_url(url)) or not chave.startswith("http"):
        return False
    partes = urlsplit(chave)
    conhecido = SITE_DE_CHECKOUT.fullmatch(partes.hostname or "")
    return bool(conhecido or CAMINHO_DE_CHECKOUT.search(partes.path))


def cortar_fim(url: str) -> str:
    while url:
        sobra = {")": url.count(")") > url.count("("), "]": url.count("]") > url.count("[")}
        if not sobra.get(url[-1], url[-1] in ".,;:!?"):
            break
        url = url[:-1]
    return url


def trechos(texto: str, partes: list[dict[str, Any]]) -> Iterator[tuple[dict[str, Any], str]]:
    bruto = texto.encode("utf-16-le", "surrogatepass")
    inicios = [2 * parte.get("startIndex", 0) for parte in partes]
    for parte, de, ate in zip(partes, inicios, [*inicios, None][1:], strict=True):
        yield parte, bruto[de:ate].decode("utf-16-le", "ignore")


def candidatos(celula: dict[str, Any], texto: str) -> Iterator[tuple[str, str, str]]:
    yield celula.get("hyperlink", ""), texto, ""
    for parte, trecho in trechos(texto, celula.get("textFormatRuns", [])):
        yield parte.get("format", {}).get("link", {}).get("uri", ""), trecho, ""
    for parte, trecho in trechos(texto, celula.get("chipRuns", [])):
        chip = parte.get("chip", {}).get("richLinkProperties", {})
        nome = trecho.removeprefix("@") or texto
        yield chip.get("uri", ""), nome, chip.get("mimeType", "")
    for achada in URL_NO_TEXTO.finditer(texto[:MAX_CELULA]):
        yield cortar_fim(achada[0]), "", ""


def links_da_celula(celula: dict[str, Any], coluna: int) -> list[Link]:
    texto = celula.get("formattedValue", "")
    links: dict[str, Link] = {}
    for bruta, rotulo, tipo in candidatos(celula, texto):
        url = CONTROLES.sub("", bruta.strip()).replace(" ", "%20")
        chave = chave_da_url(url) if len(url) <= MAX_URL else None
        if chave and len(links) < MAX_LINKS:
            nome = " ".join(rotulo[:MAX_URL].split())[:MAX_ROTULO]
            links.setdefault(chave, Link(coluna, url, nome, tipo))
    return list(links.values())
