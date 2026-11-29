from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from athena.identificacao.chaves import hash_do_email, hash_do_telefone

TipoChave = Literal["email", "telefone"]
Buscar = Callable[[TipoChave, str], Sequence[str]]


@dataclass(frozen=True)
class ClienteAchado:
    status: Literal["match", "ambiguo", "sem_chave"]
    tinha_chave: bool
    id_cliente: str | None = field(default=None, repr=False)
    chave: TipoChave | None = None
    mesma_pessoa: tuple[str, ...] = field(default=(), repr=False)


def resolver_cliente(
    email: str | None,
    telefone: str | None,
    buscar: Buscar,
    telefone_confiavel: Callable[[str], bool],
) -> ClienteAchado:
    do_email, do_telefone = hash_do_email(email), hash_do_telefone(telefone)
    tinha = bool(do_email or do_telefone)
    pelo_email = sorted(set(buscar("email", do_email))) if do_email else []
    if len(pelo_email) > 1:
        return ClienteAchado("ambiguo", tinha, chave="email")
    pelo_telefone = sorted(set(buscar("telefone", do_telefone))) if do_telefone else []
    confiavel = bool(pelo_telefone and do_telefone and telefone_confiavel(do_telefone))
    if pelo_email:
        principal = pelo_email[0]
        outros = tuple(c for c in pelo_telefone if c != principal) if confiavel else ()
        return ClienteAchado("match", tinha, principal, "email", outros)
    if len(pelo_telefone) == 1 or confiavel:
        return ClienteAchado("match", tinha, pelo_telefone[0], "telefone", tuple(pelo_telefone[1:]))
    if pelo_telefone:
        return ClienteAchado("ambiguo", tinha, chave="telefone")
    return ClienteAchado("sem_chave", tinha)
