import re
from collections.abc import Mapping, Sequence
from typing import Any

from athena.ferramentas.externo import NOTA, dobrar, termos_da_busca
from athena.ferramentas.planilhas.acervo import MAX_NOME, Acervo, Saida, segura, texto
from athena.ferramentas.planilhas.buscar import falhas_da_leitura, procurar, que_cabem
from athena.ferramentas.registro import ErroEntrada, Ferramenta

CATALOGO = "catálogo"
MAX_OUTROS = 12
PLATAFORMAS = (
    (r"\bbuy\b|buygoods", "BuyGoods"),
    (r"\bdigi\b|digistore", "Digistore24"),
    (r"\bcart\b|cartpanda", "Cartpanda"),
    (r"\bpfct\b|perfect\s*pay", "PerfectPay"),
    (r"\bpag\b|pagamerican", "PagAmerican"),
    ("amazon", "Amazon"),
    ("catalog", CATALOGO),
)
PAPEIS = (
    (r"(produtos?|product(\s*name)?)$", "produto"),
    (r"ful+fil+ment$", "fulfillment"),
    (r"status$", "status"),
    (r"dtc$", "dtc"),
    (r"upsell\s*\d*$", "upsell"),
    (r"landing\s*page$", "landingPage"),
    (r"area\s*vip|members?", "areaMembros"),
    (r"pagina\s*obrigado|.*thank", "paginaObrigado"),
    (r"pagina\s*bonus|.*bonus", "paginaBonus"),
    (r"faq", "faq"),
)
OUTRAS_PAGINAS = {"landingPage", "areaMembros", "paginaObrigado", "paginaBonus", "faq"}
NENHUMA = (
    "Nenhuma linha com esse produto na planilha. Tente o nome sem a quantidade e sem sufixos, ou "
    "um dos outrosProdutosComEsseNome."
)
INCOMPLETA = ' A leitura não viu tudo (veja "naoPesquisado" e "erros"): não diga que não existe.'
OUTRAS = (
    "outrasPaginas (área de membros, obrigado, bônus, FAQ, landing page do catálogo) e upsells "
    "NUNCA são a página de vendas nem o checkout. Upsells: só entregue se o analista pediu upsell."
)
DESCRICAO = (
    "Linhas de um produto na planilha de produtos, em TODAS as abas de uma vez: para cada linha do "
    "produto, a plataforma (BuyGoods, Digistore24, Cartpanda, PerfectPay, PagAmerican, Amazon ou o "
    "catálogo), o fulfillment, a página de vendas daquela plataforma (coluna DTC), os upsells e as "
    "outras páginas (área de membros, obrigado, bônus, FAQ, landing page do catálogo), além da "
    "lista de fulfillments diferentes e de onde aparece cada um. OBRIGATÓRIA para fulfillment "
    "(mesmo que o banco já traga um), página de vendas, checkout e upsell de um produto. Não diz o "
    "que o produto é. Passe só o nome do produto (sem quantidade) e, se souber, a plataforma do "
    "pedido."
)
PROPRIEDADES = {
    "produto": {"type": "string", "description": "Nome do produto, sem quantidade nem sufixos."},
    "plataforma": {"type": "string", "description": "Opcional: a plataforma do pedido."},
}


def nome_comparado(nome: str) -> str:
    return " ".join(re.findall("[a-z0-9]+", dobrar(nome)))


def nome_base(nome: str) -> str:
    return nome_comparado(re.sub(r"\([^)]*\)", " ", nome))


def plataforma_da_aba(aba: str) -> str | None:
    return next((nome for padrao, nome in PLATAFORMAS if re.search(padrao, dobrar(aba))), None)


def papel_da_coluna(coluna: str) -> str | None:
    nome = dobrar(coluna)
    return next((papel for padrao, papel in PAPEIS if re.match(padrao, nome)), None)


def linha_do_produto(achada: Saida, produto: str) -> Saida | None:
    linha = {"plataforma": plataforma_da_aba(achada["aba"])}
    linha |= {campo: achada[campo] for campo in ("planilha", "aba", "linha")}
    linha["produto"] = produto
    urls = {link["coluna"]: link["url"] for link in reversed(achada.get("links", []))}
    basicos = {*linha, "status"}
    for coluna, bruto in achada["dados"].items():
        papel, valor, url = papel_da_coluna(coluna), bruto.strip(), urls.get(coluna)
        if papel in ("fulfillment", "status") and valor:
            linha[papel] = valor
        elif papel == "dtc" and (url or valor):
            linha["paginaDeVendas" if url else "paginaDeVendasStatus"] = url or valor
        elif papel == "upsell" and url:
            linha.setdefault("upsells", []).append(url)
        elif papel in OUTRAS_PAGINAS and url:
            linha.setdefault("outrasPaginas", {})[papel] = url
    return linha if linha.keys() - basicos else None


def separar(achadas: Sequence[Saida], procurado: str) -> tuple[list[Saida], list[str]]:
    linhas, outros = [], []
    for achada in achadas:
        dados = achada["dados"]
        nomes = [valor for coluna, valor in dados.items() if papel_da_coluna(coluna) == "produto"]
        produto = nomes[0].strip() if nomes else ""
        if nome_base(produto) == procurado:
            linhas.append(linha_do_produto(achada, produto))
        elif procurado in nome_comparado(produto):
            outros.append(produto)
    return [linha for linha in linhas if linha], list(dict.fromkeys(outros))[:MAX_OUTROS]


def fulfillments(linhas: Sequence[Saida]) -> list[Saida]:
    por_nome: dict[str, Saida] = {}
    for linha in linhas:
        if nome := linha.get("fulfillment"):
            status = f" ({linha['status']})" if linha.get("status") else ""
            onde = f"{linha['plataforma'] or linha['aba']}: {linha['produto']}{status}"
            achado = por_nome.setdefault(nome_comparado(nome), {"nome": nome, "onde": []})
            achado["onde"].append(onde)
    return list(por_nome.values())


def leitura_do_fulfillment(achados: Sequence[Saida], aba_de: str | None) -> str:
    nomes = ", ".join(achado["nome"] for achado in achados)
    if len(achados) > 1:
        return (
            f"Fulfillment: {len(achados)} diferentes na planilha ({nomes}): liste todos ao "
            "analista, com onde aparece cada um, e peça para conferir qual é o do pedido."
        )
    if aba_de and achados:
        return (
            f"Fulfillment do pedido: {nomes} (aba da {aba_de}). As outras abas são de outras "
            "plataformas e não valem para este pedido: não as cite."
        )
    if aba_de:
        return (
            f"Fulfillment: a aba da {aba_de} não tem fulfillment preenchido para este produto; "
            "diga isso (não use o de outra plataforma)."
        )
    return f"Fulfillment: {nomes or 'nenhum preenchido na planilha para este produto'}."


def leitura_da_pagina(linhas: Sequence[Saida], pedida: str | None) -> str:
    if not pedida:
        return (
            "Página de vendas: a paginaDeVendas (coluna DTC) da linha da plataforma do pedido; sem "
            "plataforma definida, liste a de cada plataforma."
        )
    dela = next((linha for linha in linhas if linha["plataforma"] == pedida), {})
    if "paginaDeVendas" in dela:
        return (
            f"Página de vendas ({pedida}): paginaDeVendas da linha dessa plataforma. Para o "
            "checkout, abra-a com conteudo_abrir e use o botão de checkout cuja oferta bate com a "
            "quantidade."
        )
    status = dela.get("paginaDeVendasStatus")
    detalhe = f' (está "{status}")' if status else ""
    return f"Sem página de vendas (DTC) para {pedida} nesta planilha{detalhe}."


def planilha_produto(acervo: Acervo, argumentos: Mapping[str, Any]) -> Saida:
    produto, plataforma = texto(argumentos, "produto")[:MAX_NOME], texto(argumentos, "plataforma")
    if not (procurado := nome_base(produto)):
        raise ErroEntrada("Informe o nome do produto.")
    lidas = acervo.ler()
    achados = [achado.mostrado() for achado in procurar(lidas, termos_da_busca(procurado))]
    linhas, outros = separar(achados, procurado)
    pedida = plataforma_da_aba(plataforma) or plataforma[:MAX_NOME] or None
    linhas.sort(key=lambda linha: linha["plataforma"] in (None, CATALOGO))
    proprias = [linha for linha in linhas if pedida and linha["plataforma"] == pedida]
    alheias = [x["plataforma"] or x["aba"] for x in linhas if x["plataforma"] != pedida]
    valem, aba_de = proprias or linhas, pedida if proprias else None
    nomes = fulfillments(valem)
    partes = [leitura_do_fulfillment(nomes, aba_de), leitura_da_pagina(valem, pedida), OUTRAS]
    falhas, certas = falhas_da_leitura(lidas), proprias if pedida else linhas
    falta = any(all(x not in linha for linha in certas) for x in ("fulfillment", "paginaDeVendas"))
    leitura = (" ".join(partes) if valem else NENHUMA) + (INCOMPLETA if falhas and falta else "")
    cabem, total = que_cabem(valem), len(valem)
    opcionais = {
        "aviso": f"São {total} linhas; aqui vão {len(cabem)}." if len(cabem) < total else "",
        "outrasPlataformas": list(dict.fromkeys(alheias)) if proprias else [],
        "outrosProdutosComEsseNome": outros,
    }
    return (
        {"produto": produto, "plataformaPedida": pedida}
        | {"leitura": leitura, "fulfillments": nomes}
        | {chave: valor for chave, valor in opcionais.items() if valor}
        | falhas
        | {"linhas": cabem, "nota": NOTA}
    )


def ferramenta(acervo: Acervo) -> Ferramenta:
    return Ferramenta(
        "planilha_produto",
        DESCRICAO,
        PROPRIEDADES,
        segura(lambda argumentos: planilha_produto(acervo, argumentos)),
        ("produto",),
        30_000,
    )
