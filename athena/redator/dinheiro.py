import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from athena.ferramentas.contratos import Oferta
from athena.ferramentas.regras import PALAVRA, VALOR_EM_DOLAR, ler_numero
from athena.redator.conferencias import TRATAMENTO
from athena.redator.identificadores import sem_identificadores
from athena.redator.numeros import COM_UNIDADE, NUMERO, PERCENTUAL, numeros_soltos
from athena.redator.promessa import (
    DEVOLUCAO,
    SEPARADOR,
    cita_o_cliente,
    legivel,
    promete,
    promete_parte_do_valor,
)

MENOR_VALOR_SOLTO = 10
CENTAVO = Decimal("0.01")
MAIOR_VALOR = Decimal("1e12")
LETRAS_ATE_O_PAGAMENTO = 60
LETRAS_ATE_O_PERCENTUAL = 200
LETRAS_DA_CITACAO = 300
FIM_DE_FRASE = re.compile(
    r"(?<=[.!?])\s+(?=(?!US)[A-ZÀ-Ý])"
    r"|(?<![\s:,;(-])[ \t]*\n[ \t]*\n\s*+(?=[A-ZÀ-Ý][a-zà-ÿ ])"
)
ATE_OUTRO_VALOR = re.compile(rf"(?:-|\s(?:to|a|até)\s)({NUMERO})")
DOLAR_SEM_NUMERO = re.compile(rf"\b{PALAVRA}|\bUSDs?\b|(?:R ?)?\$ ?[\d.,]*", re.I)
FRETE = re.compile(r"shipping|postage|frete", re.I)
FRETE_NOSSO = re.compile(
    r"\b(?:on|by|with) us\b|noss[ao] conta|\bpor n[oó]s\b|(?<!feel )\bfree\b|gr[aá]tis|gratuit"
    r"|complimentary|\b(?:no|zero|without|sem)(?: \w+)? (?:cost|charge|expense|custo|cobran)"
    r"|\b(?:our|company(?:'s)?|nosso) (?:own )?(?:cost|expense|custo)|on the house|custo zero"
    r"|\b(?:we|company|gex|empresa)(?:'ll| will| vai)? (?:pay|pag|cover|cobre|cobri|absor|arca)"
    r"|\bpag[ao]s? pel[ao] (?!cliente)|\bpaid by (?!you\b|the customer)"
    r"|(?:\b(?:not|no(?=\s+(?:less|need))|never|without|nothing|não|nunca|sem|nada)|n't)"
    r"(?:\s+\w+){0,2}\s+(?:less|minus|menos|exclud|deduct|descont|pay|pag|charg"
    r"|cobr|subtract|subtra[ií]|at your|por sua)|de graça|\b(?:store|seller|loja)(?: will)? pa[gy]",
    re.I,
)
FRETE_INCERTO = re.compile(
    r"\b(?:not|never|nothing|zero|we|us(?!\s?\$)|our|company|gex|não|nunca|nada|nenhum|nós"
    r"|noss[ao]|empresa)\b|n't|waiv|isen|cover|cobert|absor|cortesia|remov|includ|no need|care of",
    re.I,
)
DO_REEMBOLSO = re.compile(r"\b(?:from|d[eo]) (?:(?:your|the|seu) )?(?:refund|reembols)", re.I)
CLIENTE_PAGA = re.compile(
    r"\bless\b(?! than)|\bminus\b|(?<!pelo )(?<!ao )\bmenos\b(?! (?:de|que)\b)|exclud|deduct"
    r"|not includ|não inclui|descont(?:ad|amos|ando)|\bat your (?:own )?(?:cost|expense)\b"
    r"|\byou(?:'ll| will| would| must| need to| have to)? pay\b(?!\s+(?:nothing|zero|no)\b)"
    r"|\bpaid by you\b|\bvocê (?:vai |deve |precisa )?pag(?:a|ar|ará)\b(?!\s+(?:nada|zero)\b)"
    r"|\bpor sua conta\b",
    re.I,
)
BASE = (
    r"the|your|this|that|total|full|original|product|order|purchase|price|value|amount|cost|paid"
    r"|of|for|o|a|d[eoa]s?|del|el|su|seu|sua|valor|preço|precio|produc?to|pedido|compra"
)
PERCENTUAL_SOBRE = re.compile(
    rf"({NUMERO})\s*(?:%|(?i:per ?cent|por cento))\s+(?i:of|on|over|d[eoa]|del|sobre)"
    rf"(?:[\s(]+(?:(?i:{BASE})\b|(?!(?i:and|plus|or|e|ou|mais)\b)[A-ZÀ-Ý][\w-]*)(?:'s)?)*"
    r"[\s(]+(?:US)?\$?\s*$"
)
DESCRICAO = re.compile(
    r"\b(?:(?<!in )orders?|purchase|paid|pay|charged?|costs?|price|total|placed|bottles?|units?"
    r"|invoice|pedidos?|compra|pag[aou]\w*|cobr\w+|cust(?!om)\w+|preço|valor do produto|frascos?"
    r"|unidades?)\b",
    re.I,
)


@dataclass(frozen=True)
class Valores:
    oferta: Oferta | None = field(default=None, repr=False)
    dos_pedidos: frozenset[Decimal] = field(default=frozenset(), repr=False)
    do_caso: frozenset[Decimal] = field(default=frozenset(), repr=False)
    do_cliente: frozenset[Decimal] = field(default=frozenset(), repr=False)
    do_frete: frozenset[Decimal] = field(default=frozenset(), repr=False)
    quantidades: frozenset[Decimal] = field(default=frozenset(), repr=False)

    @property
    def conhecidos(self) -> frozenset[Decimal]:
        do_caso = self.dos_pedidos | self.do_caso | self.do_cliente | self.do_frete
        if not self.oferta:
            return do_caso
        return do_caso | {em_centavos(self.oferta.valor_usd), em_centavos(self.oferta.base_usd)}


def em_centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, ROUND_HALF_UP) if abs(valor) < MAIOR_VALOR else valor


def frases(texto: str) -> list[str]:
    return FIM_DE_FRASE.split(TRATAMENTO.sub(r"\1", legivel(texto)))


def valores_do_frete(padroes: str) -> frozenset[Decimal]:
    return frozenset(
        valor
        for linha in padroes.splitlines()
        for frase in frases(linha)
        if FRETE.search(frase)
        for escrito, _, _ in valores_da_frase(frase)
        if (valor := ler_numero(escrito)) is not None
    )


def base_da_oferta(frase: str, inicio: int, oferta: Oferta) -> bool:
    perto = max(0, inicio - LETRAS_ATE_O_PERCENTUAL)
    achado = PERCENTUAL_SOBRE.search(frase, perto, inicio)
    return bool(achado) and ler_numero(achado[1]) == oferta.percentual * 100


def pago_pelo_cliente(frase: str, inicio: int, fim: int) -> bool:
    perto = max(0, inicio - LETRAS_ATE_O_PAGAMENTO)
    antes = [achado.end() for achado in CLIENTE_PAGA.finditer(frase, perto, inicio)]
    if antes and not DEVOLUCAO.search(frase[antes[-1] : inicio]):
        return True
    depois = CLIENTE_PAGA.search(frase, fim)
    if not depois or depois.end() > fim + LETRAS_ATE_O_PAGAMENTO:
        return False
    oracao = SEPARADOR.split(frase[max(0, inicio - LETRAS_DA_CITACAO) : inicio])[-1]
    resto = DO_REEMBOLSO.sub("", SEPARADOR.split(frase[depois.end() :], maxsplit=1)[0])
    return not DEVOLUCAO.search(f"{oracao}{frase[inicio : depois.start()]} {resto}")


def valor_aceito(
    valor: Decimal, frase: str, inicio: int, fim: int, valores: Valores, prometida: bool
) -> bool:
    oferta = valores.oferta
    e_a_base = oferta is not None and valor == em_centavos(oferta.base_usd)
    if oferta and valor == em_centavos(oferta.valor_usd):
        return True
    if oferta and e_a_base and base_da_oferta(frase, inicio, oferta):
        return True
    junta = " ".join(frase.split())
    e_frete = valor in valores.do_frete and FRETE.search(junta) and not FRETE_NOSSO.search(junta)
    neutro = not prometida and not FRETE_INCERTO.search(junta)
    if e_frete and (neutro or pago_pelo_cliente(frase, inicio, fim)):
        return True
    if prometida:
        return not oferta and valor in valores.do_caso
    if valor in valores.do_caso:
        return True
    if (e_a_base or valor in valores.dos_pedidos) and DESCRICAO.search(frase):
        return True
    if valor not in valores.do_cliente:
        return False
    corte = max(0, inicio - LETRAS_DA_CITACAO)
    return cita_o_cliente(frase[corte : fim + LETRAS_DA_CITACAO], inicio - corte)


def valores_da_frase(frase: str) -> Iterator[tuple[str, int, int]]:
    for achado in VALOR_EM_DOLAR.finditer(frase):
        for grupo in (1, 3, 5):
            if achado[grupo]:
                yield achado[0 if achado[grupo + 1] else grupo].strip(), *achado.span()
        ate = ATE_OUTRO_VALOR.match(frase, achado.end())
        if ate and not COM_UNIDADE.match(frase, ate.start(1)):
            yield ate[1], *ate.span()


def soltos_da_frase(frase: str, valores: Valores) -> list[str]:
    resto = frase
    for inicio, fim in sorted({(i, f) for _, i, f in valores_da_frase(frase)}, reverse=True):
        resto = f"{resto[:inicio]}{' ' * (fim - inicio)}{resto[fim:]}"
    escritos = [achado[0].strip() for achado in DOLAR_SEM_NUMERO.finditer(resto)]
    for padrao in (PERCENTUAL, COM_UNIDADE):
        resto = padrao.sub(" ", resto)
    aceitos = valores.quantidades | valores.do_caso
    if valores.oferta:
        aceitos = valores.quantidades | {em_centavos(valores.oferta.valor_usd)}
    for numero in numeros_soltos(sem_identificadores(resto)):
        lido = ler_numero(numero.lstrip("0") or "0")
        if lido is None or (lido >= MENOR_VALOR_SOLTO and lido not in aceitos):
            escritos.append(numero if lido is None else f"{lido:.2f}")
    return escritos


def valores_fora_do_lugar(texto: str, valores: Valores) -> list[str]:
    fora: list[str] = []
    for frase in frases(texto):
        prometida = promete(frase)
        for escrito, inicio, fim in valores_da_frase(frase):
            lido = ler_numero(escrito)
            if lido is None:
                fora.append(escrito)
            elif not valor_aceito(lido, frase, inicio, fim, valores, prometida):
                fora.append(f"{lido:.2f}")
        if prometida:
            fora += soltos_da_frase(frase, valores)
    return list(dict.fromkeys(fora))


def promessas_abertas(texto: str) -> list[str]:
    return [frase.strip() for frase in frases(texto) if promete_parte_do_valor(frase)]
