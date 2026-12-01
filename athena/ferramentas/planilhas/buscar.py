import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from athena.ferramentas.externo import NOTA, dobrar, termos_da_busca
from athena.ferramentas.planilhas.acervo import MAX_NOME, Acervo, Lida, Saida, segura, texto
from athena.ferramentas.planilhas.linhas import linha_mostrada
from athena.ferramentas.registro import ErroEntrada, Ferramenta
from athena.planilhas.grade import Aba, Linha

LIMITE_PADRAO, MAX_LINHAS = 8, 25
TETO_DO_RESULTADO = 18_000
MAX_OCORRENCIAS = 50
SEM_TERMOS = (
    'Informe em "termos" as palavras a procurar (ex.: nome do produto, "reembolso", "garantia").'
)
DESCRICAO = (
    "Busca nas planilhas da base de conhecimento (produtos, políticas, links, contatos, "
    "procedimentos), em todas as abas, as linhas que contêm os termos, sem diferenciar acentos nem "
    "maiúsculas. Devolve cada linha com o nome das colunas, os links reais das células e onde está "
    "(planilha, aba, linha). Comece por aqui em perguntas sobre produto, política, prazo, garantia "
    "ou link."
)
PROPRIEDADES = {
    "termos": {
        "type": "string",
        "description": (
            'Palavras a procurar, separadas por espaço (ex.: "ProdutoX reembolso"). A linha '
            "precisa ter todas; se nenhuma tiver, voltam as que têm mais termos."
        ),
    },
    "planilha": {"type": "string", "description": "Opcional: nome da planilha onde buscar."},
    "aba": {"type": "string", "description": "Opcional: nome da aba, para buscar só nela."},
    "limite": {"type": "integer", "description": "Opcional: de 1 a 25 linhas (padrão 8)."},
}


class Achado(NamedTuple):
    presentes: int
    vezes: int
    planilha: str
    aba: Aba
    linha: Linha

    def mostrado(self) -> Saida:
        onde = {"planilha": self.planilha, "aba": self.aba.folha.titulo}
        return onde | linha_mostrada(self.aba, self.linha)


def pontos(linha: Linha, termos: Sequence[str]) -> tuple[int, int]:
    dobrada = dobrar(" \x01 ".join([*linha.valores, *(link.url for link in linha.links)]))
    contagens = [min(dobrada.count(termo), MAX_OCORRENCIAS) for termo in termos]
    return sum(vezes > 0 for vezes in contagens), sum(contagens)


def procurar(lidas: Sequence[Lida], termos: Sequence[str]) -> list[Achado]:
    achados = [
        Achado(*pontos(linha, termos), lida.nome, aba, linha)
        for lida in lidas
        for aba in lida.abas
        for linha in aba.dados
    ]
    melhor = max((achado.presentes for achado in achados), default=0)
    escolhidos = [achado for achado in achados if achado.presentes == melhor > 0]
    return sorted(escolhidos, key=lambda achado: -achado.vezes)


def falhas_da_leitura(lidas: Sequence[Lida]) -> Saida:
    nao_pesquisado = [
        {"planilha": lida.nome, "aba": aba.folha.titulo, "pesquisadoAteALinha": aba.lida_ate}
        for lida in lidas
        for aba in lida.abas
        if aba.tem_mais
    ]
    erros = [{"planilha": lida.nome, "erro": lida.erro} for lida in lidas if lida.erro]
    listas = {"naoPesquisado": nao_pesquisado, "erros": erros}
    return {chave: lista for chave, lista in listas.items() if lista}


def que_cabem(itens: Iterable[Saida]) -> list[Saida]:
    resultados: list[Saida] = []
    usado = 0
    for item in itens:
        usado += len(json.dumps(item, ensure_ascii=False))
        if resultados and usado > TETO_DO_RESULTADO:
            break
        resultados.append(item)
    return resultados


def aviso(total: int, mostrados: int, abas: int, incompleta: bool) -> str:
    if total:
        sobra = f"Há {total} linhas; aqui vão as {mostrados} primeiras."
        return f'{sobra} Refine os termos ou informe "aba".' if total > mostrados else ""
    onde = f"{abas} aba(s)"
    if incompleta:
        return (
            f"Nada encontrado na parte pesquisada de {onde}, mas a busca não viu tudo (veja "
            '"naoPesquisado" e "erros"): leia o resto com planilha_ler antes de dizer que a '
            "informação não existe."
        )
    return (
        f"Nada encontrado para esses termos em {onde}. Tente outras palavras (sinônimos, o nome em "
        "inglês) ou veja as abas com planilha_listar."
    )


def limite_pedido(argumentos: Mapping[str, Any]) -> int:
    pedido = texto(argumentos, "limite").removesuffix(".0")
    valor = int(pedido) if pedido.isdecimal() else 0
    return min(valor, MAX_LINHAS) or LIMITE_PADRAO


def planilha_buscar(acervo: Acervo, argumentos: Mapping[str, Any]) -> Saida:
    termos = termos_da_busca(texto(argumentos, "termos"))
    if not termos:
        raise ErroEntrada(SEM_TERMOS)
    aba = texto(argumentos, "aba")
    lidas = acervo.ler(texto(argumentos, "planilha"), aba)
    abas, falhas = sum(len(lida.abas) for lida in lidas), falhas_da_leitura(lidas)
    if aba and not abas and "erros" not in falhas:
        raise ErroEntrada(
            f'Não há aba chamada "{aba[:MAX_NOME]}". Veja as abas com planilha_listar.'
        )
    achados = procurar(lidas, termos)
    resultados = que_cabem(achado.mostrado() for achado in achados[: limite_pedido(argumentos)])
    presentes = achados[0].presentes if achados else len(termos)
    parcial = f"Nenhuma linha tem todos os termos; estas têm {presentes} de {len(termos)}."
    avisos = {
        "parcial": parcial if presentes < len(termos) else "",
        "aviso": aviso(len(achados), len(resultados), abas, bool(falhas)),
    }
    saida = {"termos": termos, "total": len(achados), "resultados": resultados, "nota": NOTA}
    return saida | {chave: valor for chave, valor in avisos.items() if valor} | falhas


def ferramenta(acervo: Acervo) -> Ferramenta:
    return Ferramenta(
        "planilha_buscar",
        DESCRICAO,
        PROPRIEDADES,
        segura(lambda argumentos: planilha_buscar(acervo, argumentos)),
        ("termos",),
        26_000,
    )
