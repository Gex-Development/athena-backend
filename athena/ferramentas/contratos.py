import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    JsonValue,
    ValidationError,
    computed_field,
    model_validator,
)
from pydantic_core import CoreSchema, PydanticCustomError, core_schema


def esconder_entrada(dados: Any, validar: Callable[[Any], Any]) -> Any:
    try:
        return validar(dados)
    except ValidationError as falha:
        titulo = falha.title
        erros = [
            {"type": PydanticCustomError(e["type"], e["msg"]), "loc": e["loc"], "input": None}
            for e in falha.errors()
        ]
    raise ValidationError.from_exception_data(titulo, erros, hide_input=True)


def em_utc(horario: datetime) -> datetime:
    try:
        return horario.astimezone(UTC)
    except OverflowError:
        raise ValueError("horário fora do intervalo aceito") from None


def so_finitos(valor: Any) -> Any:
    try:
        json.dumps(valor, allow_nan=False)
    except ValueError:
        raise ValueError("número fora do intervalo aceito") from None
    return valor


class Modelo(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, allow_inf_nan=False)

    @classmethod
    def __get_pydantic_core_schema__(cls, fonte: Any, seguir: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_wrap_validator_function(esconder_entrada, seguir(fonte))

    def __repr_args__(self) -> Any:
        visiveis = int | float | Decimal | date | BaseModel
        return [(nome, v) for nome, v in super().__repr_args__() if isinstance(v, visiveis)]


class Confianca(StrEnum):
    ALTA = "alta"
    A_CONFIRMAR = "a_confirmar"
    INDEFINIDO = "indefinido"


class Celula(StrEnum):
    SAC = "sac"
    RETENCAO = "retencao"
    BKO = "bko"
    H48 = "48h"


class Prioridade(StrEnum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Canal(StrEnum):
    EMAIL = "email"
    SMS = "sms"
    WHATSAPP = "whatsapp"
    HELPDESK_BUYGOODS = "helpdesk_buygoods"


class Mensagem(Modelo):
    conversa_id: int
    contato_id: int
    texto: str
    recebida_em: datetime


class EntradaFlood(Modelo):
    mensagem: Mensagem


class SaidaFlood(BaseModel):
    barrada: bool
    motivo: Literal["duplicada", "rajada"] | None = None


class Fala(Modelo):
    autor: Literal["cliente", "agente"]
    em_utc: Annotated[AwareDatetime, AfterValidator(em_utc)]
    texto: str


class EntradaClassificacao(Modelo):
    conversa_id: int
    canal: Canal
    falas: list[Fala] = Field(min_length=1)
    produto: str | None = None
    resumo_pedido: Annotated[dict[str, JsonValue] | None, AfterValidator(so_finitos)] = None


class Classificacao(Modelo):
    motivo: str | None
    submotivo: str | None = None
    provavel: str | None = None
    confianca: Confianca
    versao_catalogo: str

    @model_validator(mode="after")
    def motivo_so_com_confianca_alta(self) -> Classificacao:
        if self.confianca != Confianca.ALTA and self.motivo is not None:
            raise ValueError(
                "motivo só vai preenchido com confiança alta; o palpite vai em provavel"
            )
        return self


class SaidaClassificacao(Modelo):
    classificacao: Classificacao
    custo_usd: float | None
    falha_do_submotivo: str | None = None


class SaidaIrritacao(Modelo):
    irritacao: int | None = Field(ge=1, le=5)
    confianca: Confianca
    custo_usd: float | None


class SaidaCelula(Modelo):
    celula: Celula | None = None
    confianca: Confianca = Confianca.INDEFINIDO
    seguinte: bool = False


class SaidaSinais(Modelo):
    irritacao: SaidaIrritacao
    ameaca_disputa: bool | None = None
    celula: SaidaCelula = SaidaCelula()


class EntradaBuscaPedido(Modelo):
    email: str | None = None
    telefone: str | None = None
    codigo: str | None = None
    falas: list[Fala] = []

    @model_validator(mode="after")
    def alguma_chave(self) -> EntradaBuscaPedido:
        chaves = (self.email, self.telefone, self.codigo)
        textos = [fala.texto for fala in self.falas]
        if not any(texto and texto.strip() for texto in (*chaves, *textos)):
            raise ValueError("informe e-mail, telefone, código ou as falas da conversa")
        return self


class PedidoEncontrado(Modelo):
    codigo: str
    codigo_incerto: bool = False
    codigos_do_grupo: list[str] = []
    grupo: str
    plataforma: str
    produto: str | None = None
    comprado_em: datetime | None = None
    fora_da_garantia: bool = False
    como_achou: Literal["contato", "codigo", "outra_conversa", "ia", "corrigido"]

    @computed_field(repr=False)
    @property
    def permite_automatico(self) -> bool:
        return self.como_achou in ("contato", "corrigido") and not self.codigo_incerto


class SaidaBuscaPedido(Modelo):
    status: Literal["encontrado", "ambiguo", "sem_chave", "sem_grupo_na_janela"]
    pedidos: list[PedidoEncontrado]
    consultas: int = 0
    custo_extracao_usd: float | None = None

    @model_validator(mode="after")
    def encontrado_so_com_pedido(self) -> SaidaBuscaPedido:
        if (self.status == "encontrado") != bool(self.pedidos):
            raise ValueError("encontrado exige pedido, e os outros status não têm pedido")
        return self


class EntradaFicha(Modelo):
    codigo: str
    plataforma: str | None = Field(default=None, pattern=r"\S")


Desfecho = Literal[
    "sem_estorno", "estorno_parcial", "estorno_com_restocking", "estorno_total", "disputa"
]


class FichaPedido(Modelo):
    codigo: str
    plataforma: str
    valor_sem_taxas_usd: Decimal
    base_incompleta: bool = False
    valor_cobrado_usd: Decimal
    estornado_usd: Decimal = Decimal("0")
    desfecho: Desfecho
    garantia_ate: date | None = None


class SaidaFicha(Modelo):
    status: Literal["encontrada", "nao_encontrada", "ambigua"]
    ficha: FichaPedido | None = None

    @model_validator(mode="after")
    def encontrada_so_com_ficha(self) -> SaidaFicha:
        if (self.status == "encontrada") != bool(self.ficha):
            raise ValueError("encontrada exige ficha, e os outros status não têm ficha")
        return self


class EntradaRastreio(Modelo):
    codigo: str
    plataforma: str = Field(pattern=r"\S")


class Rastreio(Modelo):
    codigo_rastreio: str | None = None
    transportadora: str | None = None
    status: str | None = None
    enviado_em: AwareDatetime | None = None
    entregue_em: AwareDatetime | None = None


class SaidaRastreio(Modelo):
    situacao: Literal["pedido_achado", "pedido_nao_achado", "dois_clientes"] = "pedido_achado"
    rastreios: list[Rastreio] = []


class EntradaRisco(Modelo):
    classificacao: Classificacao
    ficha: FichaPedido | None = None
    irritacao: int | None = Field(ge=1, le=5)
    minutos_sem_resposta: float = Field(default=0, ge=0)
    ameaca_disputa: bool | None = None
    irritacao_subindo: bool | None = None
    celula_lida: Celula | None = None
    celula_gravada: Celula | None = None


class Risco(BaseModel):
    score: float = Field(ge=0, le=1)
    prioridade: Prioridade
    celula: Celula
    fatores: dict[str, float] = {}
    sem_leitura: list[str] = []


class EntradaConhecimento(Modelo):
    pergunta: str
    motivo: str | None = None
    anterior: str = ""


class TrechoConhecimento(Modelo):
    titulo: str
    texto: str
    fonte: str


class SaidaConhecimento(Modelo):
    trechos: list[TrechoConhecimento]
    disponiveis: list[str] = Field(default_factory=list)
    nao_abertas: list[str] = Field(default_factory=list)
    cortadas: list[str] = Field(default_factory=list)


class EntradaOferta(Modelo):
    motivo: str | None
    ficha: FichaPedido
    recusas_anteriores: int = Field(default=0, ge=0)
    irritado: bool = False


class Oferta(BaseModel):
    percentual: Decimal = Field(ge=0, le=Decimal("0.30"))
    valor_usd: Decimal
    base_usd: Decimal
    precisa_humano: bool = False


class EntradaChecagem(Modelo):
    texto: str
    canal: Canal
    oferta: Oferta | None = None
    ficha: FichaPedido | None = None


class SaidaChecagem(Modelo):
    aprovada: bool
    problemas: list[str] = []


class EntradaGravacao(Modelo):
    conversa_id: int
    mensagem_id: int | None = Field(None, gt=0, lt=2**63, strict=True)
    atributos: dict[str, str | int | float | bool | None] = {}
    nota_privada: str | None = None
    etiquetas: list[str] = []
    celula: Celula | None = None
    repasse: Celula | None = None
    rastreios_do_caso: list[str] = []
    leitura: dict[str, str | int | float | bool | None] = {}
    resolver: bool = False
    reclassificada: bool = False


class SaidaGravacao(Modelo):
    gravados: list[str]
    preservados_do_humano: list[str] = []
