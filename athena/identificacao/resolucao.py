from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.cliente import TipoChave, resolver_cliente
from athena.identificacao.extracao import Candidatos
from athena.identificacao.janela import normalizar_codigo
from athena.identificacao.pedidos import Chaves, Indice

ComoAchou = Literal["contato", "outra_conversa", "codigo", "ia"]


def exigir_id_do_contato(id_contato: object) -> None:
    if type(id_contato) is not int or id_contato <= 0:
        raise ValueError("o id do contato precisa ser um inteiro positivo")


@dataclass(frozen=True)
class Contato:
    email: str | None = field(default=None, repr=False)
    telefone: str | None = field(default=None, repr=False)
    id_contato: int | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.id_contato is not None:
            exigir_id_do_contato(self.id_contato)


@dataclass(frozen=True)
class Dono:
    status: Literal["match", "ambiguo", "sem_chave"]
    como_achou: ComoAchou | None = None
    clientes: tuple[str, ...] = field(default=(), repr=False)
    codigo: str | None = field(default=None, repr=False)


def sem_vazios(valores: Iterable[str | None]) -> frozenset[str]:
    return frozenset(valor for valor in valores if valor)


def montar_chaves(
    emails: Iterable[str | None], telefones: Iterable[str | None], codigos: Iterable[str]
) -> Chaves:
    return Chaves(
        clientes=sem_vazios(map(hash_do_email, emails)),
        telefones=sem_vazios(map(hash_do_telefone, telefones)),
        codigos=frozenset(codigos),
    )


def chaves_dos_contatos(contatos: Sequence[Contato], codigos: Iterable[str]) -> Chaves:
    return montar_chaves((c.email for c in contatos), (c.telefone for c in contatos), codigos)


def chaves_dos_candidatos(candidatos: Candidatos) -> Chaves:
    return montar_chaves(candidatos.emails, candidatos.telefones, candidatos.pedidos)


def pelo_contato(contatos: Sequence[Contato], indice: Indice) -> Dono:
    com_dono = Indice(grupo for grupo in indice.grupos.values() if grupo.id_cliente)
    achados = [
        resolver_cliente(c.email, c.telefone, com_dono.buscar, com_dono.telefone_confiavel)
        for c in contatos
    ]
    clientes = [
        cliente
        for achado in achados
        if achado.id_cliente
        for cliente in (achado.id_cliente, *achado.mesma_pessoa)
    ]
    if clientes:
        return Dono("match", "contato", tuple(dict.fromkeys(clientes)))
    if any(achado.status == "ambiguo" for achado in achados):
        return Dono("ambiguo", "contato")
    return Dono("sem_chave")


def pela_pessoa(chaves: Chaves, indice: Indice) -> Dono:
    com_dono = Indice(grupo for grupo in indice.grupos.values() if grupo.id_cliente)
    pelo_email = {c for h in chaves.clientes for c in com_dono.buscar("email", h)}
    donos = {h: set(com_dono.buscar("telefone", h)) for h in chaves.telefones}
    donos = {telefone: achados for telefone, achados in donos.items() if achados}
    confiaveis = {h for h in donos if com_dono.telefone_confiavel(h)}
    if len(pelo_email) > 1:
        return Dono("ambiguo", "outra_conversa")
    if pelo_email:
        outros = {c for h in confiaveis for c in donos[h]} - pelo_email
        return Dono("match", "outra_conversa", (*pelo_email, *sorted(outros)))
    pelo_telefone = {c for achados in donos.values() for c in achados}
    if len(pelo_telefone) == 1 or (len(donos) == 1 and confiaveis):
        return Dono("match", "outra_conversa", tuple(sorted(pelo_telefone)))
    if pelo_telefone:
        return Dono("ambiguo", "outra_conversa")
    return Dono("sem_chave")


def pelo_codigo(codigos: Iterable[str], indice: Indice, como_achou: ComoAchou) -> Dono:
    for codigo in codigos:
        donos = sem_vazios(grupo.id_cliente for grupo in indice.do_codigo(codigo))
        if len(donos) > 1:
            return Dono("ambiguo", como_achou)
        if donos:
            return Dono("match", como_achou, tuple(donos), normalizar_codigo(codigo))
    return Dono("sem_chave")


def pelos_candidatos(candidatos: Candidatos, indice: Indice) -> Dono:
    dono = pelo_codigo(candidatos.pedidos, indice, "ia")
    if dono.status != "sem_chave":
        return dono
    chaves: list[tuple[TipoChave, str | None]] = [
        *(("email", hash_do_email(email)) for email in candidatos.emails),
        *(("telefone", hash_do_telefone(telefone)) for telefone in candidatos.telefones),
    ]
    for tipo, chave in chaves:
        clientes = sem_vazios(indice.buscar(tipo, chave)) if chave else frozenset()
        if len(clientes) > 1:
            return Dono("ambiguo", "ia")
        if clientes:
            return Dono("match", "ia", tuple(clientes))
    return Dono("sem_chave")
