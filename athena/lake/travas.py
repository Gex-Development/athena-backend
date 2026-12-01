import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from athena.lake import esquema
from athena.lake.sql_leitura import DIALETO, SqlRecusado, ler, qualificar

LINHAS_PADRAO = 50
LINHAS_MAXIMO = 200
MIN_CODIGO = 3
MAX_DIGITOS = 18
INTEIRO = re.compile(r"-?[0-9]+")
CORTES = {
    exp.Limit: "Use LIMIT com número inteiro de pelo menos 1, sem sinal nem conta.",
    exp.Offset: "Use OFFSET com número inteiro, sem sinal nem conta.",
}
DATA = frozenset({esquema.COLUNA_DE_DATA})
FILTRO = (
    f"{esquema.COLUNA_DE_DATA} >= DATE 'AAAA-MM-DD' (ou =, >, IN, BETWEEN; data em texto, "
    "sem DATE, não vale) no WHERE de cada leitura da tabela, ligado por AND"
)
SEM_DATA = f"Falta o filtro de data em toda leitura da tabela: {FILTRO}."
DA_EMPRESA = (exp.AggFunc, exp.Group, exp.Having, exp.Window, exp.Offset)
RECUSA_FINANCEIRA = (
    "Consulta agregada sem cliente ou pedido: soma, contagem, média, agrupamento, janela e "
    "paginação só rodam quando cada leitura da tabela filtra, no WHERE, um código exato (= ou IN) "
    f"em {', '.join(sorted(esquema.ANCORAS))}. Ache o código com banco_localizar. Números da "
    "empresa (faturamento, volume de vendas, totais por período, por produto ou por loja) não "
    "estão disponíveis pela Athena: diga isso ao analista em vez de tentar outro caminho (paginar, "
    "somar por fora ou dividir por dias também não é permitido)."
)

Teste = Callable[[exp.Expression, str], bool]


@dataclass(frozen=True)
class Consulta:
    sql: str = field(repr=False)
    colunas: list[str]
    limite: int


def validar(sql: Any, limite: Any = None) -> Consulta:
    if not isinstance(sql, str):
        raise SqlRecusado("Mande o SQL em texto.")
    arvore = qualificar(ler(sql))
    lidas = [tabela for tabela in arvore.find_all(exp.Table) if tabela.db]
    if not all(filtra(tabela, data_inicial) for tabela in lidas):
        raise SqlRecusado(SEM_DATA)
    ancorada = all(filtra(tabela, codigo_exato) for tabela in lidas)
    if not ancorada and arvore.find(*DA_EMPRESA):
        raise SqlRecusado(RECUSA_FINANCEIRA)
    colunas = arvore.named_selects
    if len(set(colunas)) < len(colunas):
        raise SqlRecusado("Há colunas com o mesmo nome no SELECT: dê apelidos diferentes.")
    for tipo, defeito in CORTES.items():
        if not all(corte_valido(no) for no in arvore.find_all(tipo)):
            raise SqlRecusado(defeito)
    pedidas, do_sql = linhas_pedidas(limite), limite_do_sql(arvore)
    linhas, enviadas = min(pedidas, do_sql), min(pedidas + 1, do_sql)
    return Consulta(arvore.limit(enviadas).sql(dialect=DIALETO, comments=False), colunas, linhas)


def linhas_pedidas(limite: Any) -> int:
    texto = str(limite).strip().removesuffix(".0")
    if not INTEIRO.fullmatch(texto):
        return LINHAS_PADRAO
    return min(max(inteiro(texto), 1), LINHAS_MAXIMO)


def inteiro(texto: str) -> int:
    digitos = texto.lstrip("-0")[: MAX_DIGITOS + 1] or "0"
    return -int(digitos) if texto.startswith("-") else int(digitos)


def corte_valido(no: exp.Limit | exp.Offset) -> bool:
    valor = no.expression
    if not isinstance(valor, exp.Literal) or valor.is_string or not INTEIRO.fullmatch(valor.name):
        return False
    numero = inteiro(valor.name)
    if numero > 10**MAX_DIGITOS:
        no.set("expression", exp.Literal.number(10**MAX_DIGITOS))
    return numero >= (1 if isinstance(no, exp.Limit) else 0)


def limite_do_sql(arvore: exp.Query) -> int:
    pedido = arvore.args.get("limit")
    return inteiro(pedido.expression.name) if pedido else LINHAS_MAXIMO + 1


def filtra(tabela: exp.Table, teste: Teste) -> bool:
    dono, juncao = tabela.find_ancestor(exp.Select), tabela.parent
    onde = dono.args.get("where") if dono else None
    filtros = [onde.this] if onde else []
    if isinstance(juncao, exp.Join) and juncao.side in ("", "LEFT") and juncao.args.get("on"):
        filtros.append(juncao.args["on"])
    return any(garante(filtro, tabela.alias_or_name, teste) for filtro in filtros)


def garante(no: exp.Expression, apelido: str, teste: Teste) -> bool:
    no = no.unnest()
    if isinstance(no, exp.And):
        return any(garante(parte, apelido, teste) for parte in no.flatten())
    if isinstance(no, exp.Or):
        return all(garante(parte, apelido, teste) for parte in no.flatten())
    return teste(no, apelido)


def eh_coluna(no: exp.Expression, apelido: str, nomes: frozenset[str]) -> bool:
    return isinstance(no, exp.Column) and no.table == apelido and no.name in nomes


def data_inicial(no: exp.Expression, apelido: str) -> bool:
    if isinstance(no, exp.Between):
        pontas = (no.args["low"], no.args["high"])
        return eh_coluna(no.this, apelido, DATA) and all(map(constante, pontas))
    if isinstance(no, exp.In):
        dias = no.expressions
        return eh_coluna(no.this, apelido, DATA) and bool(dias) and all(map(constante, dias))
    if isinstance(no, (exp.GTE, exp.GT, exp.EQ)) and eh_coluna(no.this, apelido, DATA):
        return constante(no.expression)
    invertida = isinstance(no, (exp.LTE, exp.LT, exp.EQ))
    return invertida and eh_coluna(no.expression, apelido, DATA) and constante(no.this)


def constante(no: exp.Expression) -> bool:
    invalidos = (exp.Column, exp.Query, exp.Null, exp.Boolean)
    return not isinstance(no.unnest(), exp.Literal) and not no.find(*invalidos)


def codigo_exato(no: exp.Expression, apelido: str) -> bool:
    if isinstance(no, exp.In):
        valores = no.expressions
        return eh_ancora(no.this, apelido) and bool(valores) and all(map(eh_codigo, valores))
    if not isinstance(no, exp.EQ):
        return False
    pares = ((no.this, no.expression), (no.expression, no.this))
    return any(eh_ancora(lado, apelido) and eh_codigo(valor) for lado, valor in pares)


def eh_ancora(no: exp.Expression, apelido: str) -> bool:
    while isinstance(no, (exp.Lower, exp.Upper, exp.Paren)):
        no = no.this
    return eh_coluna(no, apelido, esquema.ANCORAS)


def eh_codigo(no: exp.Expression) -> bool:
    return isinstance(no, exp.Literal) and no.is_string and len(no.name.strip()) >= MIN_CODIGO
