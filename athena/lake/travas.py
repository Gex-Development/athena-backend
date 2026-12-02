import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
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
    corte: f"Use {corte.key.upper()} com número inteiro de pelo menos 1, sem sinal nem conta."
    for corte in (exp.Limit, exp.Offset)
}
DATA = frozenset({esquema.COLUNA_DE_DATA})
FILTRO = (
    f"{esquema.COLUNA_DE_DATA} >= DATE 'AAAA-MM-DD' (ou =, >, IN, BETWEEN; data em texto, "
    "sem DATE, não vale) no WHERE de cada leitura da tabela, ligado por AND"
)
SEM_DATA = f"Falta o filtro de data em toda leitura da tabela: {FILTRO}."
DATAS = frozenset({esquema.COLUNA_DE_DATA, "dt_transacao_utc"})
DATA_INVALIDA = (
    f"Comparação que {' ou '.join(sorted(DATAS))} não aceita: compare com DATE 'AAAA-MM-DD' "
    "válida, TIMESTAMP, current_date, now(), conta com INTERVAL, date_add, date_trunc ou outra "
    "coluna de data. Texto, número, NULL, IS NULL, LIKE, CASE, TRY_CAST, lista entre parênteses e "
    "conversão de outra coluna não valem; para linha sem par no JOIN, use id_transacao IS NULL."
)
SEM_VALOR = (exp.Like, exp.ILike, exp.RegexpLike, exp.Is)
COMPARACOES = (
    *(exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.In),
    *(exp.NullSafeEQ, exp.NullSafeNEQ, *SEM_VALOR),
)
DE_LINHA = (exp.Column, exp.Query)
AGORA = (exp.CurrentDate, exp.CurrentTimestamp)
TIPO = exp.DataType.Type
TIPOS_DE_DATA = (TIPO.DATE, TIPO.TIMESTAMP, TIPO.TIMESTAMPTZ)
DE_TEXTO = (exp.Cast, exp.Date, exp.FromISO8601Date, exp.FromISO8601Timestamp)
QUE_MANTEM = (*DE_TEXTO, exp.AtTimeZone, exp.TimestampTrunc, exp.DateTrunc, exp.LastDay)
FUSOS = ("at_timezone", "with_timezone")
DIA = r"\d{4}-\d{2}-\d{2}"
HORA = r"[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?"
FUSO = r"(?:Z| ?[+-]\d{2}:\d{2}| [A-Za-z][\w/+-]*)"
MOMENTO = re.compile(rf"({DIA}({HORA})?)(?(2){FUSO}?)", re.ASCII)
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
    corte_interno: bool = False
    contagem: bool = False


def validar(sql: Any, limite: Any = None) -> Consulta:
    if not isinstance(sql, str):
        raise SqlRecusado("Mande o SQL em texto.")
    arvore = qualificar(ler(sql))
    if any(map(compara_data_errado, arvore.find_all(*COMPARACOES))):
        raise SqlRecusado(DATA_INVALIDA)
    lidas = [tabela for tabela in arvore.find_all(exp.Table) if tabela.db]
    if not all(filtra(tabela, data_inicial) for tabela in lidas):
        raise SqlRecusado(SEM_DATA)
    ancorada = all(filtra(tabela, codigo_exato) for tabela in lidas)
    if not ancorada and arvore.find(*DA_EMPRESA):
        raise SqlRecusado(RECUSA_FINANCEIRA)
    nomes = arvore.named_selects
    if len(set(nomes)) < len(nomes):
        raise SqlRecusado("Há colunas com o mesmo nome no SELECT: dê apelidos diferentes.")
    for tipo, defeito in CORTES.items():
        if not all(map(corte_valido, arvore.find_all(tipo))):
            raise SqlRecusado(defeito)
    for corte in arvore.find_all(*CORTES):
        if inteiro(corte.expression.unnest().name) > 10**MAX_DIGITOS:
            corte.set("expression", exp.Literal.number(10**MAX_DIGITOS))
    linhas = min(linhas_pedidas(limite), limite_do_sql(arvore))
    interno = any(corte.parent is not arvore for corte in arvore.find_all(*CORTES))
    enviado = arvore.limit(linhas + 1).sql(dialect=DIALETO, comments=False)
    contagem = all(isinstance(coluna.unalias(), exp.Count) for coluna in arvore.selects)
    return Consulta(enviado, nomes, linhas, interno, contagem)


def linhas_pedidas(limite: Any) -> int:
    if isinstance(limite, (int, float)) and abs(limite) > LINHAS_MAXIMO:
        return LINHAS_MAXIMO if limite > 0 else 1
    texto = str(limite).strip().removesuffix(".0")
    if not INTEIRO.fullmatch(texto):
        return LINHAS_PADRAO
    return min(max(inteiro(texto), 1), LINHAS_MAXIMO)


def inteiro(texto: str) -> int:
    digitos = texto.lstrip("-0") or "0"
    numero = int(digitos) if len(digitos) <= MAX_DIGITOS else 10**MAX_DIGITOS + 1
    return -numero if texto.startswith("-") else numero


def corte_valido(no: exp.Limit | exp.Offset) -> bool:
    valor = no.expression.unnest()
    if not isinstance(valor, exp.Literal) or valor.is_string or not INTEIRO.fullmatch(valor.name):
        return False
    return inteiro(valor.name) >= 1


def limite_do_sql(arvore: exp.Query) -> int:
    pedido = arvore.args.get("limit")
    return inteiro(pedido.expression.unnest().name) if pedido else LINHAS_MAXIMO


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


def compara_data_errado(no: exp.Expression) -> bool:
    lados = [lado.unnest() for lado in no.iter_expressions()]
    if any(isinstance(lado, exp.Tuple) and any(map(da_tabela, lado.expressions)) for lado in lados):
        return True
    if not any(map(da_tabela, lados)):
        return False
    return isinstance(no, SEM_VALOR) or not all(map(serve_de_data, lados))


def da_tabela(no: exp.Expression) -> bool:
    return eh_data(no) and any(coluna.name in DATAS for coluna in no.find_all(exp.Column))


def serve_de_data(no: exp.Expression) -> bool:
    return eh_data(no) or isinstance(no, exp.Query)


def eh_data(no: exp.Expression | None) -> bool:
    no = no.unnest() if no else exp.Null()
    if isinstance(no, exp.Column):
        return no.name in DATAS or no.name not in esquema.COLUNAS
    if isinstance(no, AGORA):
        return True
    if isinstance(no, (exp.Add, exp.Sub)):
        return eh_data(no.this) and isinstance(no.expression, exp.Interval)
    if isinstance(no, exp.DateAdd):
        inteira = INTEIRO.fullmatch(no.expression.sql())
        return bool(inteira) and tem_unidade(no) and eh_data(no.this)
    if isinstance(no, exp.Anonymous):
        valor, fuso = [*no.expressions, None, None][:2]
        return no.name.lower() in FUSOS and eh_texto(fuso) and eh_data(valor)
    if not isinstance(no, QUE_MANTEM) or isinstance(no, exp.TryCast):
        return False
    if isinstance(no, exp.Cast) and no.to.this not in TIPOS_DE_DATA:
        return False
    if isinstance(no, exp.AtTimeZone) and not eh_texto(no.args.get("zone")):
        return False
    if isinstance(no, (exp.TimestampTrunc, exp.DateTrunc)) and not tem_unidade(no):
        return False
    if isinstance(no, DE_TEXTO) and eh_texto(no.this):
        so_dia = isinstance(no, (exp.Date, exp.FromISO8601Date)) or no.is_type(TIPO.DATE)
        return data_valida(no.this.name, so_dia)
    return eh_data(no.this)


def eh_texto(no: exp.Expression | None) -> bool:
    return isinstance(no, exp.Literal) and no.is_string


def tem_unidade(no: exp.Expression) -> bool:
    return isinstance(no.args.get("unit"), exp.Var)


def data_valida(texto: str, so_dia: bool) -> bool:
    momento = MOMENTO.fullmatch(texto)
    if not momento or (so_dia and len(texto) > 10):
        return False
    try:
        datetime.fromisoformat(momento[1])
    except ValueError:
        return False
    return True


def constante(no: exp.Expression) -> bool:
    return not no.find(*DE_LINHA)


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
