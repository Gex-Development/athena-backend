import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
DE_IA = ("athena.ia.", "athena.sensor.")
PERMITIDOS = {
    "athena",
    "collections",
    "dataclasses",
    "datetime",
    "decimal",
    "enum",
    "hashlib",
    "json",
    "pydantic",
    "pydantic_core",
    "re",
    "typing",
    "unicodedata",
    "zoneinfo",
}
DINAMICOS = {"__import__", "eval", "exec"}


def arquivo_do(modulo: str) -> Path | None:
    caminho = RAIZ.joinpath(*modulo.split("."))
    candidatos = (caminho.with_suffix(".py"), caminho / "__init__.py")
    return next((c for c in candidatos if c.is_file()), None)


def importados(modulo: str, arquivo: Path) -> set[str]:
    pacote = modulo if arquivo.name == "__init__.py" else modulo.rpartition(".")[0]
    nomes = set()
    for no in ast.walk(ast.parse(arquivo.read_text(encoding="utf-8"))):
        if isinstance(no, ast.Import):
            nomes |= {alias.name for alias in no.names}
        elif isinstance(no, ast.ImportFrom):
            origem = resolve_name("." * no.level + (no.module or ""), pacote)
            nomes |= {origem, *(f"{origem}.{alias.name}" for alias in no.names)}
        elif isinstance(no, ast.Name) and no.id in DINAMICOS:
            nomes.add(no.id)
    return nomes


def tudo_que_usa(modulo: str) -> set[str]:
    vistos, fila = set(), [modulo]
    while fila:
        atual = fila.pop()
        if atual and atual not in vistos:
            vistos.add(atual)
            fila.append(atual.rpartition(".")[0])
            arquivo = arquivo_do(atual)
            fila += importados(atual, arquivo) if arquivo else []
    return vistos


def proibidos(modulo: str) -> set[str]:
    return {
        nome
        for nome in tudo_que_usa(modulo)
        if nome.split(".")[0] not in PERMITIDOS or f"{nome}.".startswith(DE_IA)
    }


@pytest.mark.parametrize("modulo", ["regras", "ficha"])
def test_ferramenta_de_dinheiro_nao_alcanca_nenhum_modelo_de_ia(modulo):
    assert arquivo_do(f"athena.ferramentas.{modulo}")
    assert proibidos(f"athena.ferramentas.{modulo}") == set()


def test_a_busca_enxerga_a_ia_de_quem_usa_por_tabela():
    assert "athena.ia.openrouter" in proibidos("athena.ferramentas.pedidos")


@pytest.mark.parametrize(
    ("arquivo", "codigo", "achado"),
    [
        ("ferramentas/regras.py", "from ..ia import openrouter", "athena.ia.openrouter"),
        ("ferramentas/regras.py", "from .. import ia", "athena.ia"),
        ("ferramentas/__init__.py", "from athena.ia import openrouter", "athena.ia.openrouter"),
        ("__init__.py", "from .sensor import jev", "athena.sensor.jev"),
        ("ferramentas/regras.py", "import anthropic", "anthropic"),
        ("ferramentas/regras.py", "import requests", "requests"),
        ("ferramentas/regras.py", "from urllib.request import urlopen", "urllib.request"),
        ("ferramentas/regras.py", "import importlib", "importlib"),
        ("ferramentas/regras.py", "__import__('openai')", "__import__"),
    ],
)
def test_a_busca_acha_a_ia_escondida(tmp_path, monkeypatch, arquivo, codigo, achado):
    monkeypatch.setitem(globals(), "RAIZ", tmp_path)
    (tmp_path / "athena" / "ferramentas").mkdir(parents=True)
    for nome in ("__init__.py", "ferramentas/__init__.py", "ferramentas/regras.py"):
        (tmp_path / "athena" / nome).write_text(codigo if nome == arquivo else "")

    assert achado in proibidos("athena.ferramentas.regras")
