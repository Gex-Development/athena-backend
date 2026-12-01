from collections.abc import Iterator

from sqlglot import exp
from sqlglot.optimizer.scope import Scope, traverse_scope

NULAVEIS = (exp.Null, exp.Nullif, exp.Try, exp.TryCast, exp.SplitPart, exp.RegexpExtract)


class Linhagem:
    def __init__(self, arvore: exp.Query) -> None:
        escopos = traverse_scope(arvore)
        self.origens: dict[int, list[exp.Expression]] = {}
        self.nomes: dict[int, set[str]] = {}
        self.nulas: set[int] = set()
        for escopo in escopos:
            self.ligar(escopo)
        for coluna in arvore.find_all(exp.Column):
            if not coluna.table:
                dono = coluna.find_ancestor(exp.Select, exp.SetOperation)
                self.origens[id(coluna)] = projecoes(dono, coluna.name)
        for escopo in escopos:
            for projecao in projecoes(escopo.expression):
                self.marcar(projecao)

    def ligar(self, escopo: Scope) -> None:
        for coluna in escopo.columns:
            if fonte := escopo.sources.get(coluna.table):
                derivada = isinstance(fonte, Scope)
                lidas = projecoes(fonte.expression, coluna.name) if derivada else []
                self.origens[id(coluna)] = lidas

    def marcar(self, projecao: exp.Expression) -> None:
        self.nomes[id(projecao)] = self.nomes_de(colunas(projecao))
        if self.pode_ser_nula(projecao):
            self.nulas.add(id(projecao))

    def nomes_de(self, lidas: Iterator[exp.Column]) -> set[str]:
        nomes: set[str] = set()
        for coluna in lidas:
            origens = self.origens.get(id(coluna))
            nomes.update(*(self.nomes.get(id(o), ()) for o in origens or []))
            nomes |= set() if origens else {coluna.name}
        return nomes

    def pode_ser_nula(self, no: exp.Expression) -> bool:
        pilha = [no]
        while pilha:
            atual = pilha.pop()
            if isinstance(atual, NULAVEIS) or self.le_nula(atual):
                return True
            if isinstance(atual, exp.Coalesce):
                if all(map(self.pode_ser_nula, atual.iter_expressions())):
                    return True
            else:
                pilha += resultados(atual)
        return False

    def le_nula(self, no: exp.Expression) -> bool:
        return any(id(origem) in self.nulas for origem in self.origens.get(id(no), []))


def resultados(no: exp.Expression) -> list[exp.Expression]:
    if isinstance(no, exp.Query):
        return projecoes(no)
    if isinstance(no, exp.Case):
        return [*no.args["ifs"], no.args.get("default") or exp.Null()]
    if isinstance(no, exp.If):
        do_case = isinstance(no.parent, exp.Case)
        return [no.args["true"], *([] if do_case else [no.args.get("false") or exp.Null()])]
    return [] if isinstance(no, exp.Is) else list(no.iter_expressions())


def projecoes(consulta: exp.Expression, nome: str | None = None) -> list[exp.Expression]:
    consulta = consulta.unnest()
    if isinstance(consulta, exp.SetOperation):
        lados = (consulta.left, consulta.right)
        return [projecao for lado in lados for projecao in projecoes(lado, nome)]
    return [p for p in consulta.selects if nome is None or p.alias_or_name.lower() == nome.lower()]


def colunas(no: exp.Expression) -> Iterator[exp.Column]:
    pilha = [no]
    while pilha:
        atual = pilha.pop()
        if isinstance(atual, exp.Column):
            yield atual
        elif isinstance(atual, exp.Query):
            pilha += projecoes(atual)
        else:
            pilha += atual.iter_expressions()
