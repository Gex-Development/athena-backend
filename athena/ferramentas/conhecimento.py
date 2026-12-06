import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from itertools import takewhile
from math import log

from athena.conhecimento.padroes import ARQUIVO, Secao, normalizar, secoes_dos_padroes
from athena.ferramentas.contratos import EntradaConhecimento, SaidaConhecimento, TrechoConhecimento

MAX_TRECHOS = 5
MAX_NO_CHAT = 3
MAX_ABERTAS = 6
MAX_CARACTERES = 9000
MAX_CONTADAS = 512
PESO_DO_TITULO = 3
PESO_DO_PARENTE = 0.6
PESO_DA_ANTERIOR = 0.5
NOTA_MINIMA = 3
FRACAO_DA_MELHOR = 0.4
FRACAO_COMUM = 0.45
K1 = 1.2
B = 0.75
PALAVRA = re.compile(r"[a-z0-9]+")
MIN_LETRAS = 3
MIN_PEDIDO = 3
RAIZ = 5
PESO_DO_RASCUNHO = 0.6
LISTA_DE_COMUNS = """que com para por uma uns umas dos das nos nas num numa pelo pela pelos pelas
como mais menos sem sob ele ela eles elas voce voces seu sua seus suas meu minha nosso nossa isso
isto esse essa este esta aquele aquela ser sao foi era sera tem ter tinha vai vou pode podem deve
sobre entre quando onde qual quais quem tambem muito the and for with you your this that from are
was not but all can has have will just wants want pedido pedidos valor valores cliente clientes
dados produto produtos status analista"""
COMUNS = frozenset(LISTA_DE_COMUNS.split())
LISTA_DO_INGLES = """customer=cliente customers=cliente refund=reembolso refunds=reembolso
refunded=reembolso return=devolucao returns=devolucao returned=devolucao warranty=garantia
guarantee=garantia tracking=rastreio track=rastreio shipping=envio shipped=envio delivery=entrega
delivered=entrega cancel=cancelamento cancellation=cancelamento charge=cobranca charged=cobranca
order=pedido bottle=frasco bottles=frasco money=reembolso doctor=medico allergy=alergia
reaction=reacao"""
DO_INGLES = dict(par.split("=") for par in LISTA_DO_INGLES.split())
LISTA_DE_PARENTES = """refun=reemb,estor reemb=estor,devol estor=reemb money=reemb retur=devol
devol=reemb,garan garan=devol,satis warra=garan guara=garan prazo=garan,dias track=rastr
rastr=envio,entre shipp=envio,rastr entre=envio,rastr charg=contes,disput dispu=charg
conte=charg cance=reten,reemb cancel=reten desco=reemb,reten ofert=reten,reemb upsel=upgra,reten
upgra=upsel medic=saude saude=medic,reaca alerg=saude,reaca reaca=saude sms=sms email=rascu,assin
respo=rascu rascu=respo,assin macro=rascu,padra taxa=repos,devol repos=taxa estoq=repos,taxa
frasc=unida,lacra unida=frasc"""
PARENTES = {
    termo: lista.split(",")
    for termo, lista in (par.split("=") for par in LISTA_DE_PARENTES.split())
}
PEDIDO_DE_TEXTO = re.compile(
    r"\b(resposta|rascunho|responder|responde|escreve|escrever|redigir|redija|e-?mail|sms|macro"
    r"|mensagem pra|mensagem para|monte|monta|draft|reply)\b"
)
DO_RASCUNHO = ("rascu", "estru", "padra", "mensa", "assin", "ouro")


def raiz(palavra: str) -> str:
    return palavra if palavra.isdigit() else palavra[:RAIZ]


def termos(texto: str) -> list[str]:
    palavras = (DO_INGLES.get(p, p) for p in PALAVRA.findall(normalizar(texto)))
    return [raiz(p) for p in palavras if len(p) >= MIN_LETRAS and p not in COMUNS]


def guardar(pesos: dict[str, float], termo: str, peso: float) -> None:
    pesos[termo] = max(pesos.get(termo, 0.0), peso)


def pesar(texto: str, peso: float, pesos: dict[str, float]) -> None:
    for termo in termos(texto):
        guardar(pesos, termo, peso)
        for parente in PARENTES.get(termo, ()):
            guardar(pesos, parente, peso * PESO_DO_PARENTE)


def procurados(entrada: EntradaConhecimento) -> dict[str, float]:
    pesos: dict[str, float] = {}
    pesar(entrada.anterior, PESO_DA_ANTERIOR, pesos)
    pesar(f"{entrada.pergunta} {entrada.motivo or ''}", 1.0, pesos)
    if PEDIDO_DE_TEXTO.search(normalizar(entrada.pergunta)):
        for termo in DO_RASCUNHO:
            guardar(pesos, termo, PESO_DO_RASCUNHO)
    return pesos


@lru_cache(maxsize=MAX_CONTADAS)
def contar(secao: Secao) -> Counter[str]:
    return Counter(termos(secao.titulo) * PESO_DO_TITULO + termos(secao.texto))


def ordenar(secoes: Sequence[Secao], pesos: Mapping[str, float]) -> list[tuple[float, Secao]]:
    total = len(secoes)
    com_o_termo = Counter(termo for secao in secoes for termo in contar(secao))
    tamanhos = [contar(secao).total() for secao in secoes]
    media = sum(tamanhos) / total if total and sum(tamanhos) else 1.0
    uteis = {
        termo: peso * log(1 + (total - vezes + 0.5) / (vezes + 0.5))
        for termo, peso in pesos.items()
        if 0 < (vezes := com_o_termo[termo]) <= total * FRACAO_COMUM
    }
    notas = []
    for secao, tamanho in zip(secoes, tamanhos, strict=True):
        contagem = contar(secao)
        ajuste = K1 * (1 - B + B * tamanho / media)
        nota = sum(
            peso * contagem[termo] * (K1 + 1) / (contagem[termo] + ajuste)
            for termo, peso in uteis.items()
            if contagem[termo]
        )
        notas.append((nota, secao))
    return sorted((par for par in notas if par[0] > 0), key=lambda par: -par[0])


def no_teto[T: (Secao, TrechoConhecimento)](itens: Iterable[T], maximo: int) -> list[T]:
    escolhidos: list[T] = []
    usados = 0
    for item in itens:
        if len(escolhidos) >= maximo:
            break
        if escolhidos and usados + len(item.texto) > MAX_CARACTERES:
            continue
        escolhidos.append(item)
        usados += len(item.texto)
    return escolhidos


def escolher(ordenadas: Sequence[tuple[float, Secao]]) -> list[Secao]:
    if not ordenadas or ordenadas[0][0] < NOTA_MINIMA:
        return []
    piso = ordenadas[0][0] * FRACAO_DA_MELHOR
    fortes = takewhile(lambda par: par[0] >= piso, ordenadas)
    return no_teto((secao for _, secao in fortes), MAX_TRECHOS)


def por_palavras(entrada: EntradaConhecimento, secoes: Sequence[Secao]) -> list[Secao]:
    return escolher(ordenar(secoes, procurados(entrada)))


def trecho(secao: Secao) -> TrechoConhecimento:
    return TrechoConhecimento(titulo=secao.titulo, texto=secao.texto, fonte=ARQUIVO.name)


def achar(pedido: str, secoes: Sequence[Secao]) -> Secao | None:
    chave = " ".join(normalizar(pedido).split())
    if len(chave) < MIN_PEDIDO:
        return None
    comeca = re.compile(rf"(?<![a-z0-9]){re.escape(chave)}")
    titulos = [(normalizar(secao.titulo), secao) for secao in secoes]
    testes = (str.__eq__, lambda titulo, _: comeca.search(titulo), lambda titulo, c: titulo in c)
    achadas = (secao for teste in testes for titulo, secao in titulos if teste(titulo, chave))
    return next(achadas, None)


def abrir(pedidos: Sequence[str], secoes: Sequence[Secao]) -> tuple[list[Secao], list[str]]:
    achadas = [(pedido, achar(pedido, secoes)) for pedido in pedidos[:MAX_ABERTAS]]
    abertas = list(dict.fromkeys(secao for _, secao in achadas if secao is not None))
    return abertas, [pedido for pedido, secao in achadas if secao is None]


def com_abertas(
    saida: SaidaConhecimento, pedidos: Sequence[str], secoes: Sequence[Secao]
) -> SaidaConhecimento:
    abertas, fechados = abrir(pedidos, secoes)
    titulos = {secao.titulo for secao in abertas}
    juntos = [*map(trecho, abertas), *(t for t in saida.trechos if t.titulo not in titulos)]
    trechos = no_teto(juntos, MAX_NO_CHAT)
    dentro = {t.titulo for t in trechos}
    cortadas = [secao.titulo for secao in abertas if secao.titulo not in dentro]
    disponiveis = [] if trechos and not fechados else [secao.titulo for secao in secoes]
    mudanca = {
        "trechos": trechos,
        "disponiveis": disponiveis,
        "nao_abertas": fechados,
        "cortadas": cortadas,
    }
    return saida.model_copy(update=mudanca)


def buscar_conhecimento(
    entrada: EntradaConhecimento, secoes: tuple[Secao, ...] | None = None
) -> SaidaConhecimento:
    atuais = secoes_dos_padroes() if secoes is None else secoes
    escolhidas = por_palavras(entrada, atuais)
    return SaidaConhecimento(trechos=[trecho(secao) for secao in escolhidas[:MAX_TRECHOS]])
