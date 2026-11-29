import hashlib
import re

TELEFONE_DOS_EUA = re.compile(r"1?([2-9][0-8]\d{8})", re.ASCII)


def resumo(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def hash_do_email(email: str | None) -> str | None:
    normalizado = (email or "").strip().lower()
    return resumo(normalizado) if normalizado else None


def digitos_do_telefone(telefone: str | None) -> str | None:
    numero = TELEFONE_DOS_EUA.fullmatch(re.sub(r"[^0-9]", "", telefone or ""))
    return numero[1] if numero else None


def hash_do_telefone(telefone: str | None) -> str | None:
    digitos = digitos_do_telefone(telefone)
    return resumo(digitos) if digitos else None
