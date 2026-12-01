import pytest

from athena.conteudo import pdf
from athena.conteudo.pagina import LeituraFalhou
from athena.conteudo.pdf import ler_pdf, limpar_pagina
from tests.pdf_falso import montar_pdf


def test_texto_por_pagina_e_links():
    links = ["https://a.com/x", "https://a.com/x", "https://b.com/cart", "javascript:x"]
    lido = ler_pdf(montar_pdf([["Garantia", "60 dias"], [], ["Fim"]], links))

    assert (lido.total, lido.paginas) == (3, ["Garantia\n60 dias", "", "Fim"])
    assert (lido.links, lido.texto_cortado) == (["https://a.com/x", "https://b.com/cart"], False)


def test_espacos_e_letras_ligadas_sao_limpos():
    assert limpar_pagina(" a\0  b \n\n\n\n c\t\n") == "a b\n\nc"
    assert limpar_pagina("Of/f_ice di/f_f_icult conﬁar") == "Office difficult confiar"


@pytest.mark.parametrize("corpo", [b"", b"segredo", b"%PDF-1.7\nsegredo"])
def test_arquivo_que_nao_e_pdf(corpo):
    with pytest.raises(LeituraFalhou, match="não é um PDF válido"):
        ler_pdf(corpo)


def test_pdf_com_senha_e_recusado_e_so_com_senha_de_dono_e_lido():
    with pytest.raises(LeituraFalhou, match="protegido por senha"):
        ler_pdf(montar_pdf([["segredo"]], senha="x"))

    assert ler_pdf(montar_pdf([["Texto"]], senha="", dono="y")).paginas == ["Texto"]


def test_limites_de_paginas_de_texto_e_de_tempo(monkeypatch):
    corpo = montar_pdf([["abcd"]] * 3, ["https://a.com/1", "https://a.com/2"])

    assert (pdf.MAX_PAGINAS, pdf.MAX_TEXTO, pdf.MAX_LINKS, pdf.PRAZO) == (400, 4_000_000, 300, 25)
    assert ler_pdf(corpo, prazo=-1).paginas == ["abcd"]
    monkeypatch.setattr(pdf, "MAX_TEXTO", 6)
    cortado = ler_pdf(corpo)
    assert (cortado.paginas, cortado.texto_cortado) == (["abcd", "ab"], True)
    monkeypatch.setattr(pdf, "MAX_PAGINAS", 1)
    monkeypatch.setattr(pdf, "MAX_LINKS", 1)
    assert ler_pdf(corpo) == pdf.Documento(3, ["abcd"], ["https://a.com/1"])


def test_pagina_que_descomprime_demais_fica_vazia_e_nada_lido_fica_na_memoria(monkeypatch):
    leitor = pdf.abrir(montar_pdf([["x" * 76_000_000], ["Dois"]]))
    monkeypatch.setattr(pdf, "abrir", lambda corpo: leitor)

    assert (ler_pdf(b"").paginas, leitor.resolved_objects) == (["", "Dois"], {})
