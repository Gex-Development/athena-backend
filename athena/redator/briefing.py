from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationInfo, field_validator

from athena.ferramentas.contratos import Canal, Modelo, Oferta, esconder_entrada


class SemRepr(Modelo):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    def __repr_args__(self) -> list[tuple[str | None, Any]]:
        return []

    def __setattr__(self, nome: str, valor: Any) -> None:
        esconder_entrada(valor, lambda novo: super(SemRepr, self).__setattr__(nome, novo))

    @field_validator("*", mode="before")
    @classmethod
    def vazio_e_nulo(cls, valor: Any, campo: ValidationInfo) -> Any:
        opcional = cls.model_fields[campo.field_name or ""].default is None
        return None if opcional and isinstance(valor, str) and not valor.strip() else valor


class PedidoDoBriefing(SemRepr):
    codigo: str = Field(min_length=1)
    dono: str | None = None
    produto: str | None = None
    tipo: str | None = None
    quantidade: int | None = None
    valor_sem_taxas_usd: Decimal | None = None
    valor_cobrado_usd: Decimal | None = None
    comprado_em: date | None = None
    situacao: str | None = None
    plataforma: str | None = None
    rastreio: str | None = None


class Briefing(SemRepr):
    cliente: str = Field(min_length=1)
    objetivo: str = Field(min_length=1)
    mensagens_do_cliente: str = Field(min_length=1)
    respostas_da_equipe: str | None = None
    primeiro_contato: bool
    transferido: bool = False
    assinatura: str = Field(min_length=1)
    idioma: Literal["en", "pt", "es"] = "en"
    canal: Canal = Canal.EMAIL
    produto: str | None = None
    ficha_do_produto: str | None = None
    pedidos: tuple[PedidoDoBriefing, ...] = ()
    pedido_a_cancelar: str | None = None
    pedido_localizado: bool = False
    macro_do_analista: str | None = None
    situacao: str | None = None
    oferta: Oferta | None = None
    nao_dizer: str | None = None
    extras: str | None = None
    personalizacao: str | None = None
