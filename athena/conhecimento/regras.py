from collections.abc import Mapping, Sequence
from contextlib import nullcontext

from sqlalchemy import Connection, Engine, text

from athena.conhecimento.padroes import (
    ARQUIVO,
    ETIQUETAS,
    Etiqueta,
    Secao,
    ler_etiquetas,
    secoes_do_arquivo,
)
from athena.sensor.catalogo import carregar, ler_yaml

LER = text("SELECT titulo, regra, apagada FROM athena.regras ORDER BY titulo")

type Banco = Engine | Connection


def ler_regras(banco: Banco) -> dict[str, str | None]:
    with nullcontext(banco) if isinstance(banco, Connection) else banco.connect() as conexao:
        linhas = conexao.execute(LER)
        return {linha.titulo: None if linha.apagada else linha.regra for linha in linhas}


def juntar(do_arquivo: Sequence[Secao], salvas: Mapping[str, str | None]) -> tuple[Secao, ...]:
    titulos = {secao.titulo for secao in do_arquivo}
    vivas = {titulo: regra for titulo, regra in salvas.items() if regra is not None}
    trocadas = [
        Secao(secao.titulo, vivas.get(secao.titulo, secao.texto))
        for secao in do_arquivo
        if secao.titulo in vivas or secao.titulo not in salvas
    ]
    novas = [Secao(titulo, regra) for titulo, regra in vivas.items() if titulo not in titulos]
    return (*trocadas, *novas)


def secoes_atuais(banco: Banco) -> tuple[Secao, ...]:
    salvas = ler_regras(banco)
    do_arquivo = secoes_do_arquivo()
    return juntar(do_arquivo, salvas) if salvas else do_arquivo


def titulos_atuais(banco: Banco) -> list[str]:
    return [secao.titulo for secao in secoes_atuais(banco)]


def texto_atual(banco: Banco) -> str:
    arquivo = ARQUIVO.read_text(encoding="utf-8")
    salvas = ler_regras(banco)
    if not salvas:
        return arquivo
    do_arquivo = secoes_do_arquivo()
    juntas = juntar(do_arquivo, salvas)
    if juntas == tuple(do_arquivo):
        return arquivo
    comeco = arquivo.find(do_arquivo[0].texto) if do_arquivo else -1
    abertura = arquivo[:comeco].strip() if comeco >= 0 else ""
    return "\n\n".join(filter(None, (abertura, *(secao.texto for secao in juntas))))


def regras_etiquetadas(banco: Banco) -> tuple[tuple[Secao, Etiqueta], ...]:
    motivos = [motivo.codigo for motivo in carregar().motivos]
    return ler_etiquetas(secoes_atuais(banco), ler_yaml(ETIQUETAS), motivos)
