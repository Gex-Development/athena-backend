from athena.ferramentas.planilhas.acervo import Saida
from athena.planilhas.grade import Aba, Linha, letra_da_coluna
from athena.planilhas.links import Link, e_checkout

MAX_VALOR = 600


def cortar(valor: str, limite: int) -> str:
    sobra = len(valor) - limite
    return f"{valor[:limite]}… [+{sobra} caracteres]" if sobra > 0 else valor


def link_mostrado(aba: Aba, linha: Linha, link: Link) -> Saida:
    valor = linha.valores[link.coluna] if link.coluna < len(linha.valores) else ""
    return (
        {"coluna": aba.nome_da_coluna(link.coluna), "url": link.url}
        | ({"texto": link.texto} if link.texto and link.texto != valor else {})
        | ({"arquivo": link.tipo} if link.tipo else {})
        | ({"checkout": True} if e_checkout(link.url) else {})
    )


def linha_mostrada(aba: Aba, linha: Linha) -> Saida:
    dados: dict[str, str] = {}
    for coluna, valor in enumerate(linha.valores):
        if valor:
            nome = aba.nome_da_coluna(coluna)
            unico = f"{nome} ({letra_da_coluna(coluna)})" if nome in dados else nome
            dados[unico] = cortar(valor, MAX_VALOR)
    links = [link_mostrado(aba, linha, link) for link in linha.links]
    return {"linha": linha.numero, "dados": dados} | ({"links": links} if links else {})
