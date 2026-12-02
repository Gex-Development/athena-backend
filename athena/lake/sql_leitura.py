import logging
import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from athena.lake import esquema

logging.getLogger("sqlglot").setLevel(logging.CRITICAL)

MAX_SQL = 20_000
MAX_NOS = 3_000
MAX_ASTERISCOS_JUNCOES_E_GRUPOS = (5, 10, 25)
DIALETO = "athena"
TABELA = (esquema.CATALOGO, esquema.BANCO, esquema.TABELA)
GRANDE_DEMAIS = "Consulta grande demais. Divida em consultas menores."
COLUNA_RECUSADA = (
    f"Coluna inexistente ou ambígua. Só existe {esquema.NOME_COMPLETO}, com: "
    f"{', '.join(esquema.COLUNAS)}. Apelido do SELECT só vale no ORDER BY, fora de agregação."
)
FALHAS_DO_QUALIFY = (SqlglotError, AssertionError)
EMAIL = re.compile(r"[^\s@]@[^\s@]+\.[^\s@]")
NUMERO = re.compile(r"[-+]?[0-9]{1,9}", re.ASCII)
INTERVALO_RECUSADO = "INTERVAL só com número inteiro de até 9 dígitos, como INTERVAL '7' DAY"
CONJUNTO = "with_ this expression distinct order limit offset"
ARGUMENTOS = dict(
    Select="with_ expressions distinct from_ joins where group having windows order limit offset",
    Union=CONJUNTO, Intersect=CONJUNTO, Except=CONJUNTO, Subquery="this alias", With="expressions",
    CTE="this alias", Join="this on using side kind", Table="this db catalog alias joins", Star="",
    Group="expressions", Order="this expressions", Ordered="this desc nulls_first", Cast="this to",
    Limit="expression", Offset="expression", Distinct="expressions", TableAlias="this columns",
    TryCast="this to safe requires_string", Column="this table db catalog",
    DataType="this expressions nested", Window="this partition_by order spec alias over",
    WindowSpec="kind start start_side end end_side",
)  # fmt: skip
NOS = """
Where Having From Alias Identifier Literal Boolean Null Paren Tuple Var Interval DataTypeParam
Filter WithinGroup And Or Not EQ NEQ GT GTE LT LTE Between In Like ILike Escape Is Exists Add Sub
Mul Div Mod Neg DPipe Case If NullSafeEQ NullSafeNEQ Lower Upper Trim Substring Length Replace
Concat ConcatWs Coalesce Nullif Round Abs Floor Ceil Greatest Least RegexpLike RegexpReplace
RegexpExtract SplitPart StrPosition StartsWith Reverse Pad ArrayToString Date TimeToStr StrToTime
FromISO8601Date TimestampTrunc DateTrunc DateDiff DateAdd DateSub AtTimeZone Year Quarter Month
WeekOfYear Day DayOfWeekIso LastDay Extract CurrentDate CurrentTimestamp RowNumber Rank DenseRank
Ntile DayOfYear Hour Minute Second FromISO8601Timestamp TimeToUnix UnixToTime Try Trunc ArraySize
Count CountIf Sum Avg Min Max ArgMin ArgMax AnyValue LogicalAnd LogicalOr ArrayAgg GroupConcat
Stddev StddevPop StddevSamp Variance VariancePop ApproxDistinct Anonymous ApproxQuantile Lag Lead
FirstValue LastValue NthValue PercentRank CumeDist
"""
PERMITIDOS = {getattr(exp, nome) for nome in [*ARGUMENTOS, *NOS.split()]}
FUNCOES_PELO_NOME = {"at_timezone", "with_timezone", "format_datetime"}
UNIDADES = "YEAR QUARTER MONTH WEEK DAY HOUR MINUTE SECOND MILLISECOND DOW DOY"
JUNCOES = {"", "INNER", "OUTER", "LEFT", "RIGHT", "FULL"}
REGRAS = (
    (exp.Anonymous, lambda no: no.name.lower() not in FUNCOES_PELO_NOME, "função desconhecida"),
    (exp.Table, lambda no: not isinstance(no.this, exp.Identifier), "função de tabela"),
    (exp.TableAlias, lambda no: no.columns, "lista de colunas no apelido"),
    (exp.Select, lambda no: not no.expressions, "SELECT sem colunas"),
    (exp.Alias, lambda no: troca_o_nome(no), "apelido com nome de outra coluna"),
    (exp.SetOperation, lambda no: nomes_trocados(no), "UNION trocado: use os mesmos nomes"),
    (exp.Join, lambda no: not (no.args.get("on") or no.args.get("using")), "JOIN sem ON ou USING"),
    (exp.Join, lambda no: {no.side, no.kind} - JUNCOES, "esse tipo de JOIN"),
    (exp.Interval, lambda no: not numero_de_texto(no.this), INTERVALO_RECUSADO),
    (exp.Is, lambda no: not isinstance(no.expression, exp.Null), "IS TRUE ou IS FALSE"),
    (exp.Var, lambda no: no.name.upper() not in UNIDADES.split(), "unidade de tempo"),
    ((exp.Literal, exp.Identifier), lambda no: EMAIL.search(no.name), "e-mail (banco_localizar)"),
)


class SqlRecusado(ValueError):
    pass


def ler(sql: str) -> exp.Query:
    if len(sql) > MAX_SQL or "\0" in sql:
        raise SqlRecusado(f"SQL inválido ou acima de {MAX_SQL} caracteres.")
    try:
        comandos = sqlglot.parse(sql, read=DIALETO)
    except RecursionError:
        raise SqlRecusado(GRANDE_DEMAIS) from None
    except SqlglotError:
        raise SqlRecusado("SQL com erro de sintaxe. Use o dialeto do Amazon Athena.") from None
    comandos = [c for c in comandos if not isinstance(c, (exp.Semicolon, type(None)))]
    arvore = comandos[0] if len(comandos) == 1 else None
    while isinstance(arvore, exp.Subquery) and arvore.is_wrapper:
        arvore = arvore.this.pop()
    if not isinstance(arvore, (exp.Select, exp.SetOperation)):
        raise SqlRecusado("Mande um SELECT ou WITH só, sem ; no meio nem nada após os parênteses.")
    conferir_nos(arvore)
    grupos = max((len(grupo.expressions) for grupo in arvore.find_all(exp.Group)), default=0)
    contagens = (len(asteriscos(arvore)), len([*arvore.find_all(exp.Join)]), grupos)
    if any(n > teto for n, teto in zip(contagens, MAX_ASTERISCOS_JUNCOES_E_GRUPOS, strict=True)):
        raise SqlRecusado(GRANDE_DEMAIS)
    return arvore


def numero_de_texto(no: exp.Expression | None) -> bool:
    return isinstance(no, exp.Literal) and bool(NUMERO.fullmatch(no.name))


def troca_o_nome(apelido: exp.Alias) -> bool:
    nome = apelido.alias.lower()
    lidas = {coluna.name.lower() for coluna in apelido.this.find_all(exp.Column)}
    return nome in esquema.COLUNAS and lidas != {nome}


def nomes_trocados(conjunto: exp.SetOperation) -> bool:
    lados = (conjunto.left.named_selects, conjunto.right.named_selects)
    esquerda, direita = ([nome.lower() for nome in lado] for lado in lados)
    return "*" not in esquerda + direita and esquerda != direita


def asteriscos(arvore: exp.Query) -> list[exp.Star]:
    return [no for no in arvore.find_all(exp.Star) if not isinstance(no.parent, exp.Count)]


def conferir_nos(arvore: exp.Query) -> None:
    for total, no in enumerate(arvore.walk(), start=1):
        if total > MAX_NOS:
            raise SqlRecusado(GRANDE_DEMAIS)
        aceitos = ARGUMENTOS.get(type(no).__name__, " ".join(no.args)).split()
        sobras = [] if type(no) in PERMITIDOS else [no.key.upper()]
        sobras += [f"{no.key} {a}".upper() for a, v in no.args.items() if v and a not in aceitos]
        sobras += [nome for tipo, defeito, nome in REGRAS if isinstance(no, tipo) and defeito(no)]
        if sobras:
            raise SqlRecusado(f"Não é aceito nas consultas da Athena: {sobras[0]}.")


def trocar_having(arvore: exp.Query, tipo: type[exp.Expression]) -> None:
    for select in arvore.find_all(exp.Select):
        if having := select.args.get("having"):
            select.set("having", tipo(this=having.this))


def qualificar(arvore: exp.Query) -> exp.Query:
    arvore = arvore.copy()
    trocar_having(arvore, exp.Where)
    opcoes = {"catalog": esquema.CATALOGO, "db": esquema.BANCO, "infer_schema": False}
    opcoes |= {"schema": esquema.esquema_sqlglot(), "expand_alias_refs": False}
    try:
        qualificada = qualify(arvore, dialect=DIALETO, **opcoes)
    except RecursionError:
        raise SqlRecusado(GRANDE_DEMAIS) from None
    except FALHAS_DO_QUALIFY:
        raise SqlRecusado(COLUNA_RECUSADA) from None
    trocar_having(qualificada, exp.Having)
    conferir_nos(qualificada)
    conferir_tabelas(qualificada)
    fontes = {id(c): e.sources.get(c.table) for e in traverse_scope(qualificada) for c in e.columns}
    colunas = qualificada.find_all(exp.Column)
    if asteriscos(qualificada) or not all(aceita(c, fontes.get(id(c))) for c in colunas):
        raise SqlRecusado(COLUNA_RECUSADA)
    return qualificada


def aceita(coluna: exp.Column, fonte: exp.Expression | Scope | None) -> bool:
    if coluna.table:
        return isinstance(fonte, Scope) or coluna.name in esquema.COLUNAS
    dono = coluna.find_ancestor(exp.Select, exp.SetOperation)
    perto = coluna.find_ancestor(exp.Order, exp.AggFunc, exp.Select, exp.SetOperation)
    return perto is dono.args.get("order") and coluna.name in dono.named_selects


def conferir_tabelas(arvore: exp.Query) -> None:
    locais = {cte.alias for cte in arvore.find_all(exp.CTE)}
    lidas = [t for t in arvore.find_all(exp.Table) if t.db or t.name not in locais]
    if not lidas or any((t.catalog, t.db, t.name) != TABELA for t in lidas):
        raise SqlRecusado(f"A consulta precisa ler {esquema.NOME_COMPLETO} e nenhuma outra tabela.")
