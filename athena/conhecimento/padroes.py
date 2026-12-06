import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from athena.ferramentas.contratos import Canal, Celula
from athena.ferramentas.regras import definir_celula
from athena.sensor.catalogo import CatalogoInvalido, carregar, ler_yaml

ARQUIVO = Path(__file__).with_name("padroes-gex.md")
ETIQUETAS = Path(__file__).with_name("etiquetas.yaml")
CAMPOS = {"motivos": "do catálogo", "canais": "do contrato", "plataformas": "do formato minúsculo"}
TODOS = "todos"
MARCAS_DE_TODOS = (TODOS, "todas")
GERAL = dict.fromkeys(CAMPOS, TODOS)
TITULO = re.compile(r"(#{1,3})\s+(\S.*)")
CERCA = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})(.*)")
DIRETRIZES = "Diretrizes de atendimento"
DOCUMENTO = re.compile(r"Documento \d+")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
MARCACAO = re.compile(r"[*`#\ufe0e\ufe0f]|~~|(?<!\w)_+|_+(?!\w)")
ENFEITES = frozenset({"So", "Sk", "Cf", "Me"})


@dataclass(frozen=True)
class Secao:
    titulo: str
    texto: str


@dataclass(frozen=True)
class Etiqueta:
    motivos: tuple[str, ...]
    celulas: tuple[Celula, ...]
    canais: tuple[str, ...]
    plataformas: tuple[str, ...]

    def vale(
        self, motivo: str | None = None, canal: str | None = None, plataforma: str | None = None
    ) -> bool:
        pares = ((self.motivos, motivo), (self.canais, canal), (self.plataformas, plataforma))
        return all(p is None or TODOS in aceitos or p in aceitos for aceitos, p in pares)


class EtiquetasInvalidas(CatalogoInvalido):
    pass


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).lower()


def limpar_titulo(titulo: str) -> str:
    sem_marcacao = MARCACAO.sub("", LINK.sub(r"\1", titulo))
    letras = (c for c in sem_marcacao if unicodedata.category(c) not in ENFEITES)
    return " ".join("".join(letras).split())


def dividir(markdown: str) -> tuple[Secao, ...]:
    partes: list[tuple[str, list[str]]] = []
    nas_diretrizes, documento, cerca = False, "", ""
    for linha in markdown.splitlines():
        marca = CERCA.match(linha)
        if marca and (not cerca or (marca[1].startswith(cerca) and not marca[2].strip())):
            cerca = "" if cerca else marca[1]
        achado = None if cerca else TITULO.fullmatch(linha)
        if achado and len(achado[1]) == 1:
            continue
        titulo = limpar_titulo(achado[2]) if achado else ""
        if not titulo:
            if partes:
                partes[-1][1].append(linha)
            continue
        nas_diretrizes = nas_diretrizes or titulo.startswith(DIRETRIZES)
        novo_documento = DOCUMENTO.match(titulo) if nas_diretrizes else None
        if novo_documento:
            documento = novo_documento[0]
            titulo = f"Diretrizes · {titulo}"
        elif documento:
            titulo = f"Diretrizes · {documento} · {titulo}"
        partes.append((titulo, [linha]))
    return tuple(
        Secao(titulo, "\n".join(linhas).strip())
        for titulo, linhas in partes
        if "".join(linhas[1:]).strip()
    )


@cache
def secoes_do_arquivo() -> tuple[Secao, ...]:
    return dividir(ARQUIVO.read_text(encoding="utf-8"))


def secoes_dos_padroes() -> tuple[Secao, ...]:
    return secoes_do_arquivo()


def aceito(item: Any, aceitos: Sequence[str] | None) -> bool:
    if not isinstance(item, str):
        return False
    if aceitos is None:
        return bool(item) and item == item.strip().lower() and item not in MARCAS_DE_TODOS
    return item in aceitos


def escolher(campo: str, valor: Any, aceitos: Sequence[str] | None) -> tuple[str, ...]:
    if isinstance(valor, str) and valor in MARCAS_DE_TODOS:
        return (TODOS,)
    itens = valor if isinstance(valor, list) else []
    fora = [str(item) for item in itens if not aceito(item, aceitos)]
    if fora:
        raise ValueError(f"{campo} fora {CAMPOS[campo]}: {', '.join(fora)}")
    if not itens or len(set(itens)) != len(itens):
        raise ValueError(f"{campo} precisa de {TODOS} ou de uma lista sem repetição")
    return tuple(itens)


def etiquetar(dados: Any, motivos: Sequence[str]) -> Etiqueta:
    if not isinstance(dados, dict) or set(dados) != set(CAMPOS):
        raise ValueError(f"a etiqueta precisa de {', '.join(CAMPOS)} e de mais nada")
    escolhidos = escolher("motivos", dados["motivos"], motivos)
    celulas = {definir_celula(m) for m in (motivos if TODOS in escolhidos else escolhidos)}
    return Etiqueta(
        motivos=escolhidos,
        celulas=tuple(celula for celula in Celula if celula in celulas),
        canais=escolher("canais", dados["canais"], list(Canal)),
        plataformas=escolher("plataformas", dados["plataformas"], None),
    )


def ler_etiquetas(
    secoes: Sequence[Secao], dados: Any, motivos: Sequence[str]
) -> tuple[tuple[Secao, Etiqueta], ...]:
    if not isinstance(dados, dict):
        raise EtiquetasInvalidas([f"{ETIQUETAS.name}: falta o mapa de seção para etiqueta"])
    lidas, erros = [], []
    for secao in secoes:
        try:
            lidas.append((secao, etiquetar(dados.get(secao.titulo, GERAL), motivos)))
        except ValueError as falha:
            erros.append(f"{secao.titulo}: {falha}")
    if erros:
        raise EtiquetasInvalidas(erros)
    return tuple(lidas)


@cache
def padroes_etiquetados() -> tuple[tuple[Secao, Etiqueta], ...]:
    motivos = [motivo.codigo for motivo in carregar().motivos]
    return ler_etiquetas(secoes_dos_padroes(), ler_yaml(ETIQUETAS), motivos)
