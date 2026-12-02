import re
from typing import Any

import httpx

from athena.guarda.enderecos import juntar

MAX_URL = 2_000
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
    r"/(?:checkouts?|order-?form|cart|carrinho|comprar|pagamento|payment)(?:/|$)", re.IGNORECASE
)
QUANTIDADE = re.compile(
    r"\b(\d{1,2})\s*(?:x\s*)?(bottles?|jars?|pouches?|bags?|boxes?|units?|packs?|tubs?|potes?|"
    r"frascos?|unidades?|caixas?|sach[eê]s?)\b",
    re.IGNORECASE,
)
QUANTIDADE_NA_URL = re.compile(
    r"(\d{1,2})[-_]?(units?|bottles?|btls?|jars?|potes?)(?![a-z])", re.IGNORECASE
)
URL_INVALIDA = (httpx.InvalidURL, ValueError)

Link = dict[str, Any]


def url_absoluta(bruta: str, base: str = "") -> str | None:
    bruta = bruta.strip()
    if not bruta or (bruta.startswith("#") and bruta[1:2] not in ("/", "!")):
        return None
    try:
        url = httpx.URL(juntar(base, bruta))
        if url.scheme in ("http", "https") and url.host:
            if not url.fragment.startswith(("/", "!")):
                url = url.copy_with(fragment=None)
            url = url.copy_with(raw_path=url.raw_path)
        elif url.scheme not in ("mailto", "tel"):
            return None
    except URL_INVALIDA:
        return None
    return str(url) if len(str(url)) <= MAX_URL else None


def mesma_pagina(uma: str, outra: str) -> bool:
    chaves = {(url_absoluta(url) or url).split("#")[0].removesuffix("/") for url in (uma, outra)}
    return len(chaves) == 1


def cortar_fim(url: str) -> str:
    while url:
        sobra = {")": url.count(")") > url.count("("), "]": url.count("]") > url.count("[")}
        if not sobra.get(url[-1], url[-1] in ".,;:!?"):
            break
        url = url[:-1]
    return url


def e_checkout(texto: str) -> bool:
    try:
        url = httpx.URL(texto)
        host = url.host
    except URL_INVALIDA:
        return False
    return url.scheme in ("http", "https") and bool(
        SITE_DE_CHECKOUT.fullmatch(host) or CAMINHO_DE_CHECKOUT.search(url.path)
    )


def oferta_do_texto(texto: str) -> str | None:
    achadas = QUANTIDADE.findall(texto)
    return f"{achadas[-1][0]} {achadas[-1][1].upper()}" if achadas else None


def oferta_da_url(url: str) -> str | None:
    if not (achada := QUANTIDADE_NA_URL.search(url)):
        return None
    unidade = achada[2].upper()
    return f"{achada[1]} {'BOTTLES' if unidade.startswith('BTL') else unidade}"


def link_simples(url: str) -> Link:
    link = {"texto": "", "url": url, "tipo": "link"}
    return link | {"checkout": True} if e_checkout(url) else link
