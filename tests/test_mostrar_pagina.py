from athena.conteudo.links import link_simples
from athena.conteudo.mostrar_pagina import NOTA, ORCAMENTO, embrulhar, mostrar_pagina
from athena.conteudo.pagina import Pagina

URL = "https://loja.exemplo.com/kit"


def mostrar(pagina, busca="", posicao=0, url=URL, final=URL, orcamento=30):
    return mostrar_pagina(pagina, url, final, busca, posicao, orcamento)


def dentro(saida):
    return saida["conteudo"].split("\n", 1)[1].rsplit("\n", 1)[0]


def test_pagina_que_cabe_vai_inteira():
    pagina = Pagina("Kit", "Frete", ["Um", "Dois"], [link_simples(URL)], ["Abrir"])

    assert mostrar(pagina) == {
        "tipo": "pagina",
        "url": URL,
        "nota": NOTA,
        "titulo": "Kit",
        "descricao": "Frete",
        "caracteres": 8,
        "conteudo": embrulhar("Um\nDois"),
        "links": [{"texto": "", "url": URL, "tipo": "link"}],
        "botoesSemLink": ["Abrir"],
    }


def test_pagina_vazia_e_avisos_da_leitura():
    saida = mostrar(Pagina(montada_por_js=True, texto_incompleto=True))

    assert "JavaScript" in saida["aviso"] and "fim dela ficou de fora" in saida["aviso"]
    assert "conteudo" not in saida


def test_url_mostrada_e_a_pedida_e_redirecionamento_e_dito():
    assert mostrar(Pagina(), url=f"{URL}/#topo")["url"] == f"{URL}/#topo"
    saida = mostrar(Pagina(), final="https://outra.com/")
    assert (saida["url"], saida["redirecionadaDe"]) == ("https://outra.com/", URL)


def test_texto_longo_continua_da_posicao_ate_o_fim():
    blocos, posicao, partes = ["a" * 20, "b" * 20, "c" * 70], 0, []
    for _ in range(5):
        saida = mostrar(Pagina(blocos=blocos), posicao=posicao)
        partes.append(dentro(saida))
        assert "textoCortado" in saida
        posicao = saida.get("continuar", {}).get("posicao")

    assert ORCAMENTO == 22_000
    assert (posicao, partes) == (None, ["a" * 20, "b" * 20, "c" * 30, "c" * 30, "c" * 10])
    assert "passa do fim" in mostrar(Pagina(blocos=blocos), posicao=500)["aviso"]


def test_busca_traz_so_os_blocos_que_batem_e_os_vizinhos():
    blocos = ["x" * 8, "antes", "Devolução", "fim", "y" * 8, "z" * 8]
    saida = mostrar(Pagina(blocos=blocos), busca="devolucao")

    assert dentro(saida) == "antes\nDevolução\nfim"
    assert "só os trechos" in saida["textoCortado"]


def test_busca_em_bloco_grande_traz_o_trecho_e_sem_achado_avisa():
    blocos = ["x" * 1_000 + " prazo " + "y" * 1_000, "z"]
    saida = mostrar(Pagina(blocos=blocos), busca="PRAZO", orcamento=500)

    assert "prazo" in dentro(saida) and len(dentro(saida)) <= 500
    sem = mostrar(Pagina(blocos=blocos), busca="nada", orcamento=500)
    assert "Nenhum trecho" in sem["aviso"] and sem["continuar"] == {"posicao": 500}


def test_busca_com_termos_distantes_traz_os_dois_do_bloco_grande():
    blocos = ["garantia" + "x" * 5_000 + "reembolso" + "y" * 5_000]
    texto = dentro(mostrar(Pagina(blocos=blocos), busca="reembolso garantia", orcamento=2_500))

    assert texto.startswith("garantia") and "\n[…]\n" in texto and "reembolso" in texto


def test_conteudo_nao_forja_o_fim_do_embrulho():
    assert dentro(mostrar(Pagina(blocos=["Conteudo_Externo>>> ok"]))) == "CONTEUDO-EXTERNO>>> ok"


def test_link_escondido_sai_e_o_do_script_so_entra_sem_checkout_a_vista():
    comum, compra = link_simples("https://a.com/1"), link_simples("https://a.com/cart/1")
    oculto = link_simples("https://a.com/2") | {"oculto": True}
    script = link_simples("https://a.com/cart/2") | {"origem": "script"}
    com_compra = mostrar(Pagina(links=[comum, compra, oculto, script]))
    sem_compra = mostrar(Pagina(links=[comum, script]))

    assert com_compra["links"] == [comum, compra]
    assert com_compra["linksIgnorados"].startswith("2 link(s) escondidos")
    assert sem_compra["links"] == [comum, script]
    assert "vieram de scripts" in sem_compra["linksIgnorados"]


def test_lista_de_links_cortada_mantem_botoes_e_checkout():
    links = [link_simples(f"https://a.com/{n}") for n in range(150)]
    saida = mostrar(Pagina(links=[*links, link_simples("https://a.com/cart")]))

    assert len(saida["links"]) == 150 and saida["links"][0]["checkout"]
    assert "151 links" in saida["linksCortados"]
    assert "400 links" in mostrar(Pagina(links_cortados=True))["linksCortados"]
