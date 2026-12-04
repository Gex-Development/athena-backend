import re
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from athena.identificacao.cliente import TipoChave
from athena.identificacao.janela import Compra, normalizar_codigo

MAX_CLIENTES_NO_TELEFONE = 3
MIN_CODIGO_NO_TEXTO = 5


class DoLake(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


class Chaves(DoLake):
    clientes: frozenset[str] = Field(default=frozenset(), repr=False)
    telefones: frozenset[str] = Field(default=frozenset(), repr=False)
    codigos: frozenset[str] = Field(default=frozenset(), repr=False)

    @field_validator("codigos")
    @classmethod
    def normalizados(cls, codigos: frozenset[str]) -> frozenset[str]:
        return frozenset(normalizar_codigo(codigo) for codigo in codigos) - {""}

    def vazias(self) -> bool:
        return not (self.clientes or self.telefones or self.codigos)


class Item(DoLake):
    codigo: str | None = Field(default=None, repr=False)
    tipo: str | None = None
    produto: str | None = None
    comprado_em: AwareDatetime
    cobrado_usd: Decimal
    sem_taxas_usd: Decimal | None = None
    fonte_trafego: str | None = None
    unidades: int | None = None


class Estorno(DoLake):
    codigo: str | None = Field(default=None, repr=False)
    tipo: str | None = None
    valor_usd: Decimal
    imposto_usd: Decimal = Decimal(0)

    @property
    def total_usd(self) -> Decimal:
        return self.valor_usd + self.imposto_usd

    @property
    def disputa(self) -> bool:
        return "chargeback" in (self.tipo or "").lower()


class Grupo(DoLake):
    gateway: str
    id_grupo: str = Field(repr=False)
    id_cliente: str = Field(repr=False)
    comprado_em: AwareDatetime
    codigos: tuple[str, ...] = Field(default=(), repr=False)
    produto: str | None = None
    telefone: str | None = Field(default=None, repr=False)
    clientes_no_telefone: int | None = None
    itens: tuple[Item, ...] = ()
    estornos: tuple[Estorno, ...] = ()

    @property
    def chave(self) -> tuple[str, str]:
        return self.gateway, self.id_grupo

    @property
    def codigos_com_itens(self) -> tuple[str, ...]:
        dos_itens = (item.codigo for item in self.itens if item.codigo)
        return tuple(dict.fromkeys((*self.codigos, *dos_itens)))

    @property
    def citaveis(self) -> set[str]:
        return {normalizar_codigo(c) for c in (*self.codigos_com_itens, self.id_grupo)} - {""}

    def completado_por(self, antigo: Grupo | None) -> Grupo:
        faltando = {
            campo: getattr(antigo, campo)
            for campo, valor in self
            if antigo is not None and valor in (None, ())
        }
        return self.model_copy(update=faltando)

    def compra(self) -> Compra:
        codigos = self.codigos_com_itens
        return Compra(self.gateway, self.id_grupo, self.comprado_em, codigos, self.produto)


class FontePedidos(Protocol):
    def buscar(self, chaves: Chaves) -> Sequence[Grupo]: ...


class Indice:
    def __init__(self, grupos: Iterable[Grupo] = ()) -> None:
        self.grupos: dict[tuple[str, str], Grupo] = {}
        self.juntar(grupos)

    def juntar(self, grupos: Iterable[Grupo]) -> None:
        for grupo in grupos:
            self.grupos[grupo.chave] = grupo.completado_por(self.grupos.get(grupo.chave))

    def buscar(self, tipo: TipoChave, chave: str) -> list[str]:
        campo = "id_cliente" if tipo == "email" else "telefone"
        donos = {g.id_cliente for g in self.grupos.values() if getattr(g, campo) == chave}
        return sorted(donos)

    def do_codigo(self, codigo: str) -> list[Grupo]:
        procurado = normalizar_codigo(codigo)
        return [g for g in self.grupos.values() if procurado in g.citaveis]

    def do_cliente(self, cliente: str) -> list[Grupo]:
        achados = [g for g in self.grupos.values() if g.id_cliente == cliente]
        return sorted(achados, key=lambda g: (g.comprado_em, g.id_grupo))

    def telefones_confiaveis(self, clientes: Iterable[str]) -> set[str]:
        telefones = {g.telefone for c in clientes for g in self.do_cliente(c) if g.telefone}
        return {telefone for telefone in telefones if self.telefone_confiavel(telefone)}

    def telefone_confiavel(self, telefone: str) -> bool:
        grupos = [g for g in self.grupos.values() if g.telefone == telefone]
        contagens = [g.clientes_no_telefone for g in grupos]
        conhecidas = [c for c in contagens if c is not None]
        if not conhecidas or len(conhecidas) < len(contagens):
            return False
        donos = len({g.id_cliente for g in grupos})
        return max(*conhecidas, donos) <= MAX_CLIENTES_NO_TELEFONE

    def citados_no_texto(self, textos: Iterable[str], grupos: Iterable[Grupo]) -> list[str]:
        texto = "\n".join(textos).upper()
        codigos = {c for g in grupos for c in g.citaveis if len(c) >= MIN_CODIGO_NO_TEXTO}
        return sorted(c for c in codigos if padrao_do_codigo(c).search(texto))


def padrao_do_codigo(codigo: str) -> re.Pattern[str]:
    letras = "[ #-]?".join(re.escape(letra) for letra in codigo)
    return re.compile(rf"(?<![A-Z0-9]){letras}(?![A-Z0-9])")
