import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from athena.ia.estruturado import Uso, somar
from athena.identificacao import resolucao
from athena.identificacao.extracao import Candidatos, codigos_no_texto, unicos
from athena.identificacao.janela import Compra, Regra, aplicar_janela, normalizar_codigo
from athena.identificacao.pedidos import MIN_CODIGO_NO_TEXTO, Chaves, FontePedidos, Grupo, Indice
from athena.identificacao.pessoa import OutroContato, chaves_da_pessoa
from athena.identificacao.resolucao import ComoAchou, Contato, Dono
from athena.sensor.estado import Msg

MAX_CHAVES = 50
SEPARADORES = re.compile(r"[,;/|\s]+")
CODIGO_DO_CAMPO = re.compile(rf"(?=.*[0-9])[A-Z0-9_-]{{{MIN_CODIGO_NO_TEXTO},40}}")
CODIGO = re.compile(rf"{CODIGO_DO_CAMPO.pattern}|A[A-Z0-9]{{2}}Z[A-Z0-9]{{4}}")


@dataclass(frozen=True)
class Conversa:
    mensagens: Sequence[Msg]
    primeira_mensagem: datetime
    contatos: Sequence[Contato]
    codigos_do_campo: Sequence[str] = field(default=(), repr=False)
    outros_contatos: Sequence[OutroContato] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if self.primeira_mensagem.utcoffset() is None:
            raise ValueError("a data da primeira mensagem precisa ter fuso")


@dataclass(frozen=True)
class PedidoIdentificado:
    grupo: Grupo = field(repr=False)
    como_achou: ComoAchou
    regra: Regra
    fora_da_garantia: bool
    prob_vinculo: float | None
    do_cliente: bool = False


@dataclass(frozen=True)
class Identificacao:
    status: Literal["encontrado", "ambiguo", "sem_chave", "sem_grupo_na_janela"]
    pedidos: tuple[PedidoIdentificado, ...] = ()
    consultas: int = 0
    uso: Uso | None = None
    clientes: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Vinculo:
    prob: float
    custo_usd: float | None


Extrair = Callable[[Sequence[Msg]], Candidatos]
Perguntar = Callable[[Grupo], Vinculo]
Achados = dict[Compra, tuple[Grupo, ComoAchou]]


class Busca:
    def __init__(self, fonte: FontePedidos) -> None:
        self.fonte = fonte
        self.indice = Indice()
        self.vistas: dict[str, frozenset[str]] = {}
        self.consultas = 0

    def trazer(self, chaves: Chaves) -> None:
        novas = Chaves(**{tipo: c - self.vistas.get(tipo, frozenset()) for tipo, c in chaves})
        if not novas.vazias():
            self.consultas += 1
            self.indice.juntar(g for g in self.fonte.buscar(novas) if g.id_cliente)
            self.vistas = {tipo: c | self.vistas.get(tipo, frozenset()) for tipo, c in novas}

    def de_duas_pessoas(self, codigo: str) -> bool:
        return len({g.id_cliente for g in self.indice.do_codigo(codigo)}) > 1


def codigos_do_campo(valores: Iterable[str]) -> list[str]:
    valores = (valores,) if isinstance(valores, str) else valores
    partes = (normalizar_codigo(parte) for v in valores for parte in SEPARADORES.split(v))
    return [codigo for codigo in unicos(partes) if CODIGO_DO_CAMPO.fullmatch(codigo)]


def achar_dono(
    conversa: Conversa,
    da_pessoa: Chaves,
    codigos: list[str],
    busca: Busca,
    extrair: Extrair | None,
) -> tuple[Dono, Uso | None]:
    dono = resolucao.pelo_contato(conversa.contatos, busca.indice)
    if dono.status != "sem_chave":
        return dono, None
    dono = resolucao.pela_pessoa(da_pessoa, busca.indice)
    if dono.status != "sem_chave":
        return dono, None
    dono = resolucao.pelo_codigo(codigos, busca.indice, "codigo")
    if dono.status == "match" or not extrair or not conversa.mensagens:
        return dono, None
    lidos = extrair(conversa.mensagens)
    pedidos = [c for c in lidos.pedidos if CODIGO.fullmatch(c) and not busca.de_duas_pessoas(c)]
    listas = (pedidos, lidos.emails, lidos.telefones)
    lidos = Candidatos(*(lista[:MAX_CHAVES] for lista in listas), lidos.uso)
    busca.trazer(resolucao.chaves_dos_candidatos(lidos))
    pela_ia = resolucao.pelos_candidatos(lidos, busca.indice)
    return (dono if pela_ia.status == "sem_chave" else pela_ia), lidos.uso


def cadastros_do_dono(dono: Dono, busca: Busca) -> tuple[str, ...]:
    indice = busca.indice
    telefones = indice.telefones_confiaveis(dono.clientes)
    busca.trazer(Chaves(telefones=telefones))
    confirmados = telefones & indice.telefones_confiaveis(dono.clientes)
    mesma_pessoa = {c for t in confirmados for c in indice.buscar("telefone", t)}
    return tuple(dict.fromkeys([*dono.clientes, *sorted(mesma_pessoa)]))


def grupos_do_caso(
    dono: Dono, clientes: tuple[str, ...], codigos: list[str], busca: Busca
) -> Achados:
    indice = busca.indice
    do_dono = [g for c in clientes for g in indice.do_cliente(c)]
    achados = {g.compra(): (g, dono.como_achou) for g in do_dono}
    for codigo in codigos:
        if not busca.de_duas_pessoas(codigo):
            achados = {g.compra(): (g, "codigo") for g in indice.do_codigo(codigo)} | achados
    return achados


def com_o_vinculo(uso: Uso | None, vinculos: Iterable[Vinculo]) -> Uso | None:
    for vinculo in vinculos:
        uso = uso or Uso(None, 0.0, None, None)
        uso = replace(uso, custo_usd=somar(uso.custo_usd, vinculo.custo_usd))
    return uso


def identificar(
    conversa: Conversa, fonte: FontePedidos, perguntar: Perguntar, extrair: Extrair | None = None
) -> Identificacao:
    if conversa.mensagens and not any(m.autor == "cliente" for m in conversa.mensagens):
        return Identificacao("sem_chave")
    do_texto = codigos_no_texto(conversa.mensagens)[:MAX_CHAVES]
    do_campo = codigos_do_campo(conversa.codigos_do_campo)[:MAX_CHAVES]
    codigos = unicos([*do_texto, *do_campo])
    busca = Busca(fonte)
    dos_contatos = resolucao.chaves_dos_contatos(conversa.contatos, codigos)
    da_pessoa = chaves_da_pessoa(
        conversa.contatos, conversa.outros_contatos, conversa.primeira_mensagem
    )
    busca.trazer(Chaves(**{tipo: c | getattr(da_pessoa, tipo) for tipo, c in dos_contatos}))
    dono, uso = achar_dono(conversa, da_pessoa, codigos, busca, extrair)
    if dono.status != "match":
        return Identificacao(dono.status, (), busca.consultas, uso)
    clientes = cadastros_do_dono(dono, busca)
    achados = grupos_do_caso(dono, clientes, codigos, busca)
    grupos = sorted((g for g, _ in achados.values()), key=lambda g: (g.comprado_em, *g.chave))
    citados = busca.indice.citados_no_texto((m.texto for m in conversa.mensagens), grupos)
    vinculos: list[Vinculo] = []

    def prob_do_vinculo(compra: Compra) -> float:
        vinculos.append(perguntar(achados[compra][0]))
        return vinculos[-1].prob

    escolhidas = aplicar_janela(
        [g.compra() for g in grupos],
        conversa.primeira_mensagem,
        prob_do_vinculo,
        [*citados, *codigos, dono.codigo or ""],
    )
    pedidos = tuple(
        PedidoIdentificado(
            grupo, como, e.regra, e.fora_da_garantia, e.prob_vinculo, grupo.id_cliente in clientes
        )
        for e in escolhidas
        for grupo, como in [achados[e.compra]]
    )
    status = "encontrado" if pedidos else "sem_grupo_na_janela"
    uso = com_o_vinculo(uso, vinculos)
    return Identificacao(status, pedidos, busca.consultas, uso, clientes)
