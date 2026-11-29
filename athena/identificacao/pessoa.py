import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.pedidos import Chaves
from athena.identificacao.resolucao import Contato, exigir_id_do_contato, sem_vazios

JANELA_DA_PESSOA = timedelta(days=30)
HASH = re.compile(r"[0-9a-f]{64}")

No = tuple[str, int | str]


def eh_hash(valor: object) -> bool:
    return isinstance(valor, str) and HASH.fullmatch(valor) is not None


@dataclass(frozen=True)
class OutroContato:
    id_contato: int = field(repr=False)
    conversa_em: datetime
    hash_email: str | None = field(default=None, repr=False)
    hash_telefone: str | None = field(default=None, repr=False)
    clientes: tuple[str, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        exigir_id_do_contato(self.id_contato)
        if self.conversa_em.utcoffset() is None:
            raise ValueError("a data da outra conversa precisa ter fuso")
        if not isinstance(self.clientes, tuple):
            raise ValueError("os clientes do outro contato precisam vir em tupla")
        opcionais = (v for v in (self.hash_email, self.hash_telefone) if v is not None)
        if not all(map(eh_hash, (*opcionais, *self.clientes))):
            raise ValueError("o outro contato só aceita hash, nunca o valor em claro")


def agrupar_pessoas(
    contatos: Iterable[tuple[int, str | None, str | None]],
    clientes: Iterable[tuple[int, str]] = (),
) -> dict[int, int]:
    pai: dict[No, No] = {}
    ids: set[int] = set()

    def raiz(no: No) -> No:
        pai.setdefault(no, no)
        while pai[no] != no:
            pai[no] = pai[pai[no]]
            no = pai[no]
        return no

    def ligar(id_contato: int, tipo: str, chave: str | None) -> None:
        ids.add(id_contato)
        if chave:
            pai[raiz(("contato", id_contato))] = raiz((tipo, chave))

    for id_contato, hash_email, hash_telefone in contatos:
        ligar(id_contato, "email", hash_email)
        ligar(id_contato, "telefone", hash_telefone)
    for id_contato, cliente in clientes:
        ligar(id_contato, "email", cliente)
    menor: dict[No, int] = {}
    for id_contato in sorted(ids):
        menor.setdefault(raiz(("contato", id_contato)), id_contato)
    return {id_contato: menor[raiz(("contato", id_contato))] for id_contato in ids}


def chaves_da_pessoa(
    contatos: Sequence[Contato], outros: Sequence[OutroContato], primeira_mensagem: datetime
) -> Chaves:
    daqui = [
        (
            -ordem if contato.id_contato is None else contato.id_contato,
            hash_do_email(contato.email),
            hash_do_telefone(contato.telefone),
        )
        for ordem, contato in enumerate(contatos, 1)
    ]
    dos_outros = [(o.id_contato, o.hash_email, o.hash_telefone) for o in outros]
    achados = ((o.id_contato, cliente) for o in outros for cliente in o.clientes)
    inicio = primeira_mensagem.astimezone(UTC)
    pessoas = agrupar_pessoas([*daqui, *dos_outros], achados)
    desta = {pessoas[id_contato] for id_contato, _, _ in daqui}
    na_janela = [
        o
        for o in outros
        if pessoas[o.id_contato] in desta
        and abs(o.conversa_em.astimezone(UTC) - inicio) <= JANELA_DA_PESSOA
    ]
    return Chaves(
        clientes=sem_vazios(valor for o in na_janela for valor in (o.hash_email, *o.clientes)),
        telefones=sem_vazios(o.hash_telefone for o in na_janela),
    )
