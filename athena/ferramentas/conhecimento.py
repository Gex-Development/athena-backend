import re
from collections import Counter
from functools import cache
from math import log

from athena.conhecimento.padroes import ARQUIVO, Secao, normalizar, secoes_dos_padroes
from athena.ferramentas.contratos import EntradaConhecimento, SaidaConhecimento, TrechoConhecimento

MAX_TRECHOS = 3
PESO_DO_TITULO = 3
SATURACAO = 1.5
PALAVRA = re.compile(r"[a-z0-9]+")
EMAIL = re.compile(r"\be[^\w\s]mail")
MIN_LETRAS = 3
REDUCOES = ((r"oes$", "ao"), (r"(?:ns|m)$", "n"), (r"(?<=\w{3})[es]+$", ""), (r"[ei]?[il]$", "i"))
LISTA_DE_COMUNS = """uma com para por que como qual quais quando onde dos das nos nas aos pelo
pela pelos pelas seu sua seus suas ele ela eles elas isso esse essa esses essas este esta estes
estas mas mais nao sim sem ser foi tem ter pode posso deve vai ate sobre voce voces cliente
clientes the and for you your with"""
COMUNS = frozenset(LISTA_DE_COMUNS.split())


def reduzir(palavra: str) -> str:
    for fim, troca in REDUCOES:
        palavra = re.sub(fim, troca, palavra)
    return palavra


def termos(texto: str) -> list[str]:
    palavras = PALAVRA.findall(EMAIL.sub("email", normalizar(texto)))
    return [reduzir(p) for p in palavras if len(p) >= MIN_LETRAS and p not in COMUNS]


@cache
def contar(secao: Secao) -> Counter[str]:
    return Counter(termos(secao.titulo) * PESO_DO_TITULO + termos(secao.texto.partition("\n")[2]))


def nota(secao: Secao, pesos: dict[str, float]) -> float:
    vezes = contar(secao)
    return sum(peso * vezes[t] / (vezes[t] + SATURACAO) for t, peso in pesos.items())


def ordenar(secoes: tuple[Secao, ...], procurados: set[str]) -> list[Secao]:
    com_o_termo = Counter(termo for secao in secoes for termo in contar(secao))
    conhecidos = sorted(procurados & com_o_termo.keys())
    pesos = {termo: log(1 + len(secoes) / com_o_termo[termo]) for termo in conhecidos}
    com_nota = [(nota(secao, pesos), secao) for secao in secoes]
    return [s for n, s in sorted(com_nota, key=lambda par: -par[0]) if n > 0]


def buscar_conhecimento(entrada: EntradaConhecimento) -> SaidaConhecimento:
    procurados = {*termos(entrada.pergunta), *termos(entrada.motivo or "")}
    achadas = ordenar(secoes_dos_padroes(), procurados)
    trechos = [
        TrechoConhecimento(titulo=secao.titulo, texto=secao.texto, fonte=ARQUIVO.name)
        for secao in achadas[:MAX_TRECHOS]
    ]
    return SaidaConhecimento(trechos=trechos)
