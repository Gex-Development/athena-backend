import pytest

from athena.conteudo.mostrar_pagina import NOTA, embrulhar
from athena.conteudo.mostrar_pdf import mostrar_pdf, paginas_pedidas
from athena.conteudo.pdf import Documento


def mostrar(paginas, busca="", pedidas="", posicao=0, orcamento=100, **campos):
    documento = Documento(**{"total": len(paginas), "paginas": paginas} | campos)
    return mostrar_pdf(documento, busca, pedidas, posicao, orcamento)


def test_pdf_que_cabe_vai_inteiro_e_sem_sumario():
    assert mostrar(["Um", "Dois"], links=["https://a.com/cart"]) == {
        "tipo": "pdf",
        "paginas": 2,
        "caracteres": 6,
        "nota": NOTA,
        "paginasIncluidas": [1, 2],
        "conteudo": embrulhar("[página 1]\nUm\n\n[página 2]\nDois"),
        "links": [
            {"texto": "", "url": "https://a.com/cart", "tipo": "link", "checkout": True},
        ],
    }


def test_o_que_nao_cabe_fica_no_sumario():
    saida = mostrar(["a" * 50, "b" * 50])

    assert saida["paginasIncluidas"] == [1]
    assert saida["sumario"] == "1:50 2:50"
    assert '"paginas"' in saida["comoLerMais"]
    for pedido in ({"pedidas": "1"}, {"busca": "texto"}, {"posicao": 1}):
        assert mostrar(["Texto"], **pedido)["sumario"] == "1:5"


def test_pagina_maior_que_o_orcamento_continua_da_posicao():
    paginas = ["x", "abcd" * 60, "fim"]
    primeira = mostrar(paginas, pedidas="2")
    segunda = mostrar(paginas, pedidas="2", posicao=100)
    ultima = mostrar(paginas, pedidas="2-3", posicao=200)

    assert primeira["continuar"] == {"paginas": "2", "posicao": 100}
    assert "[página 2: caracteres 1–100 de 240]" in primeira["conteudo"]
    assert '"posicao": 100]' in primeira["conteudo"]
    assert segunda["continuar"] == {"paginas": "2", "posicao": 200}
    assert "continuar" not in ultima and ultima["paginasIncluidas"] == [2, 3]
    assert "[página 2: caracteres 201–240 de 240]" in ultima["conteudo"]
    assert "passa do fim" in mostrar(paginas, pedidas="3", posicao=9)["aviso"]


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("2", [2]), ("3-1, 2", [1, 2, 3]), ("4 , 9-12", [4]), ("9", []), ("tudo", None), ("1-", None)],
)
def test_paginas_pedidas(texto, esperado):
    assert paginas_pedidas(texto, 5) == esperado


def test_pagina_que_nao_existe_e_pedido_confuso_avisam():
    fora = mostrar(["Texto"], pedidas="7")
    parcial = mostrar(["Texto"], pedidas="7", total=9)
    confuso = mostrar(["Texto"], pedidas="todas")

    assert fora["aviso"] == (
        "Não existe a página pedida (7): o PDF tem 1 página. Nenhuma página foi incluída."
    )
    assert "9 páginas, e só as primeiras 1 foram lidas. Nenhuma" in parcial["aviso"]
    assert "conteudo" not in fora
    assert fora["paginasIncluidas"] == [] and fora["sumario"] == "1:5"
    assert "Não entendi" in confuso["aviso"] and confuso["paginasIncluidas"] == [1]


def test_busca_traz_as_paginas_mais_relevantes():
    paginas = ["prazo", "nada", "Prazo de devolução", "x"]
    saida = mostrar(paginas, busca="devolucao prazo", orcamento=60)

    assert saida["paginasIncluidas"] == [1, 3]
    assert mostrar(paginas, busca="prazo", pedidas="2")["paginasIncluidas"] == [2]
    sem = mostrar(paginas, busca="garantia")
    assert "Nenhuma página contém" in sem["aviso"] and "conteudo" not in sem


def test_busca_em_pagina_grande_traz_o_trecho():
    grande = "prazo" + "x" * 5_000 + "garantia" + "y" * 5_000
    saida = mostrar([grande, "prazo"], busca="garantia prazo", orcamento=2_500)

    assert saida["paginasIncluidas"] == [1, 2]
    assert "só os trechos com a busca; a página tem 10013 caracteres]" in saida["conteudo"]
    assert "[caracteres 1–900]\nprazo" in saida["conteudo"]
    assert "[caracteres 4706–5905]\n" in saida["conteudo"] and "garantia" in saida["conteudo"]
    assert len(saida["conteudo"]) < 2_700


def test_busca_em_varias_paginas_grandes_traz_um_trecho_de_cada():
    paginas = ["prazo " + "x" * 4_000] * 3

    assert mostrar(paginas, busca="prazo", orcamento=4_000)["paginasIncluidas"] == [1, 2, 3]


def test_pdf_sem_texto_e_avisado_como_digitalizado():
    saida = mostrar(["", "1"])

    assert saida["somenteImagem"] and "OCR" in saida["aviso"]
    assert "conteudo" not in saida and "paginasIncluidas" not in saida


def test_leitura_parcial_e_avisada():
    aviso = mostrar(["Texto longo", ""], total=500, texto_cortado=True)["aviso"]

    assert "PDF com 500 páginas: só as primeiras 2 foram lidas." in aviso
    assert "passa do limite" in aviso and "1 de 2 páginas não têm texto" in aviso
