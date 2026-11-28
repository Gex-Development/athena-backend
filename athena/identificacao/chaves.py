import hashlib
import re

TAMANHO_DO_TELEFONE = 10


def resumo(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


def hash_do_email(email: str | None) -> str | None:
    normalizado = (email or "").strip().lower()
    return resumo(normalizado) if normalizado else None


def digitos_do_telefone(telefone: str | None) -> str | None:
    digitos = re.sub(r"[^0-9]", "", telefone or "")
    if len(digitos) < TAMANHO_DO_TELEFONE or not digitos.strip("0"):
        return None
    return digitos[-TAMANHO_DO_TELEFONE:]


def hash_do_telefone(telefone: str | None) -> str | None:
    digitos = digitos_do_telefone(telefone)
    return resumo(digitos) if digitos else None
