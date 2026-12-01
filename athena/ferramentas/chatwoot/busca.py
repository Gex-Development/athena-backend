import re
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from athena.ferramentas.chatwoot.entrada import limite, numero_da_conversa, texto
from athena.ferramentas.chatwoot.formatos import (
    HORARIOS,
    contato_saida,
    conversa_saida,
    digitos,
    telefone_confere,
)
from athena.ferramentas.chatwoot.leitura import ClienteLeitura, Pagina
from athena.ferramentas.chatwoot.modelos import Contato, Conversa
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.registro import ErroEntrada

PAGINAS_DE_CONTATOS = 3
MAXIMO_DE_CONTATOS = 20
CONTATOS_MOSTRADOS = 5
CONVERSAS_DE_CADA = 5
EM_PARALELO = 8
SEM_DATA = datetime.min.replace(tzinfo=UTC)
HA_MAIS = "Pode haver mais contatos ou conversas com esses dados; refine a busca."
SEM_CONVERSA = "Nenhuma conversa encontrada com esses dados nas caixas liberadas do Chatwoot."
SEM_CONTATO = "Nenhum contato encontrado com esses dados nas caixas liberadas do Chatwoot."


@dataclass(frozen=True)
class Cliente:
    telefone: str = field(default="", repr=False)
    email: str = field(default="", repr=False)
    nome: str = field(default="", repr=False)

    @property
    def termo(self) -> str:
        return self.telefone[-8:] or self.email or self.nome

    def confere(self, contato: Contato | None) -> bool:
        if contato is None:
            return not self.termo
        return (
            (not self.telefone or telefone_confere(self.telefone, contato.telefone))
            and (not self.email or self.email == (contato.email or "").strip().lower())
            and self.nome.casefold() in (contato.nome or "").casefold()
        )


def ler_cliente(argumentos: Mapping[str, Any]) -> Cliente:
    telefone, email, nome = (texto(argumentos.get(c)) for c in ("telefone", "email", "nome"))
    if telefone and len(digitos(telefone)) < 8:
        raise ErroEntrada("Telefone curto demais: informe com DDD (pelo menos 8 dígitos).")
    if email and not re.fullmatch(r"[^\s@]+@[^\s@]+", email):
        raise ErroEntrada("E-mail inválido.")
    if len(nome) == 1:
        raise ErroEntrada("Nome curto demais: informe pelo menos 2 letras.")
    return Cliente(digitos(telefone), email.lower(), nome)


def achar_contatos(leitor: ClienteLeitura, cliente: Cliente, prazo: Prazo) -> Pagina[Contato]:
    pagina = leitor.contatos(cliente.termo, PAGINAS_DE_CONTATOS, prazo)
    achados = tuple(contato for contato in pagina.itens if cliente.confere(contato))
    cabem = len(achados) <= MAXIMO_DE_CONTATOS
    return Pagina(achados[:MAXIMO_DE_CONTATOS], pagina.completa and cabem)


def conversas_de(
    leitor: ClienteLeitura, contatos: Iterable[Contato], prazo: Prazo
) -> list[Pagina[Conversa]]:
    falhas: list[FalhaChatwoot] = []

    def uma(contato: Contato) -> Pagina[Conversa]:
        try:
            return leitor.conversas_do_contato(contato.id, prazo)
        except FalhaChatwoot as falha:
            falhas.append(falha)
            return Pagina((), False)

    with ThreadPoolExecutor(EM_PARALELO) as executor:
        paginas = list(executor.map(uma, contatos))
    if falhas and len(falhas) == len(paginas):
        raise falhas[0]
    return paginas


def recentes_primeiro(conversas: Iterable[Conversa]) -> list[Conversa]:
    unicas = {conversa.numero: conversa for conversa in conversas}.values()
    return sorted(unicas, key=lambda c: (c.ultima_atividade or SEM_DATA, c.numero), reverse=True)


def buscar_conversas(
    leitor: ClienteLeitura, argumentos: Mapping[str, Any], prazo: Prazo
) -> dict[str, Any]:
    cliente = ler_cliente(argumentos)
    if texto(argumentos.get("conversa")):
        achada = leitor.conversa(numero_da_conversa(argumentos["conversa"]), prazo)
        achadas, completa = [achada] if achada and cliente.confere(achada.contato) else [], True
    elif cliente.termo:
        contatos = achar_contatos(leitor, cliente, prazo)
        paginas = conversas_de(leitor, contatos.itens, prazo)
        achadas = recentes_primeiro(c for pagina in paginas for c in pagina.itens)
        completa = contatos.completa and all(pagina.completa for pagina in paginas)
    else:
        raise ErroEntrada("Informe telefone, e-mail, nome ou número da conversa.")
    mostradas = achadas[: limite(argumentos.get("limite"), 10, 20)]
    notas = [] if mostradas else [SEM_CONVERSA]
    if len(achadas) > len(mostradas):
        notas.append(f"Mostrando {len(mostradas)} de {len(achadas)} conversas; o máximo é 20.")
    if not completa:
        notas.append(HA_MAIS)
    nota = {"nota": " ".join(notas)} if notas else {}
    if not mostradas:
        return {"conversas": []} | nota
    saidas = [conversa_saida(c, leitor.nome_da_caixa(c.caixa, prazo), True) for c in mostradas]
    return {"conversas": saidas, "horarios": HORARIOS} | nota


def contatos_do_cliente(
    leitor: ClienteLeitura, telefone: str, email: str, prazo: Prazo
) -> Pagina[Contato]:
    buscas = [Cliente(email=email), Cliente(telefone=telefone)]
    paginas = [achar_contatos(leitor, busca, prazo) for busca in buscas if busca.termo]
    unicos = {contato.id: contato for pagina in paginas for contato in pagina.itens}
    return Pagina(tuple(unicos.values()), all(pagina.completa for pagina in paginas))


def consultar_contato(
    leitor: ClienteLeitura, argumentos: Mapping[str, Any], prazo: Prazo
) -> dict[str, Any]:
    cliente = ler_cliente(argumentos)
    if not (cliente.telefone or cliente.email):
        raise ErroEntrada("Informe o telefone ou o e-mail do cliente.")
    achados = contatos_do_cliente(leitor, cliente.telefone, cliente.email, prazo)
    contatos = achados.itens[:CONTATOS_MOSTRADOS]
    paginas = conversas_de(leitor, contatos, prazo)
    completa = achados.completa and len(contatos) == len(achados.itens)
    completa = completa and all(p.completa or len(p.itens) >= CONVERSAS_DE_CADA for p in paginas)
    nota = {} if completa else {"nota": HA_MAIS}
    if not contatos:
        return {"contatos": [], "nota": SEM_CONTATO} | nota
    saidas = []
    for contato, pagina in zip(contatos, paginas, strict=True):
        conversas = [
            conversa_saida(c, leitor.nome_da_caixa(c.caixa, prazo), False)
            for c in recentes_primeiro(pagina.itens)[:CONVERSAS_DE_CADA]
        ]
        dados = {"id": contato.id, "conta": leitor.conta} | contato_saida(contato)
        saidas.append(dados | ({"conversas": conversas} if conversas else {}))
    return {"contatos": saidas, "horarios": HORARIOS} | nota
