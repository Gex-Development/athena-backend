import sys
from types import SimpleNamespace

import pytest

from athena.conteudo import extracao
from athena.conteudo.extracao import extrair
from athena.conteudo.leitor_html import ler_html
from athena.conteudo.pagina import LeituraFalhou
from athena.conteudo.pdf import ler_pdf
from athena.guarda.busca import Baixado
from tests.pdf_falso import montar_pdf

URL = "https://loja.exemplo.com/"


def test_pagina_texto_e_pdf_sao_lidos_no_processo_separado():
    html = "<title>Ação</title><p>Oi</p><a href='/x'>X</a>"
    pagina = Baixado(URL, "html", html.encode("latin-1"), "text/html; charset=latin1")
    corpo = montar_pdf([["Garantia"]], ["https://a.com/x"])

    assert extrair(pagina) == ler_html(html, URL)
    assert extrair(Baixado(URL, "texto", b"Um\nDois")).blocos == ["Um", "Dois"]
    assert extrair(Baixado(URL, "pdf", corpo)) == ler_pdf(corpo)
    with pytest.raises(LeituraFalhou, match="não é um PDF válido"):
        extrair(Baixado(URL, "pdf", b"segredo"))


@pytest.mark.parametrize(
    ("programa", "prazo", "mensagem"),
    [("import time; time.sleep(60)", 0.3, "passou do prazo"), ("raise SystemExit(1)", 30, "ler")],
)
def test_leitura_lenta_ou_quebrada_e_encerrada(monkeypatch, programa, prazo, mensagem):
    monkeypatch.setattr(extracao, "COMANDO", (sys.executable, "-c", programa))

    with pytest.raises(LeituraFalhou, match=mensagem):
        extrair(Baixado(URL, "html", b"segredo"), prazo=prazo)


def test_processo_separado_tem_prazo_e_limite_de_memoria(monkeypatch):
    falso = SimpleNamespace(RLIMIT_AS=9, setrlimit=lambda *limite: sys.exit(limite))
    monkeypatch.setitem(sys.modules, "resource", falso)

    with pytest.raises(SystemExit) as saida:
        extracao.main()
    assert (extracao.PRAZO, saida.value.code) == (35, (9, (512 * 1024 * 1024,) * 2))


def test_processo_separado_nao_recebe_segredo_do_ambiente(monkeypatch):
    monkeypatch.setenv("ATHENA_OPENROUTER_API_KEY", "ficticio")
    programa = "import json, os; print(json.dumps({'titulo': str(dict(os.environ))}))"
    monkeypatch.setattr(extracao, "COMANDO", (sys.executable, "-c", programa))

    assert "ficticio" not in extrair(Baixado(URL, "html", b"")).titulo
