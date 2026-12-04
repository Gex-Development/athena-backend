from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, JsonValue, model_validator

from athena.ferramentas.contratos import (
    Canal,
    Celula,
    Classificacao,
    Confianca,
    Fala,
    FichaPedido,
    Mensagem,
    Modelo,
    Oferta,
    PedidoEncontrado,
    Rastreio,
    Risco,
    SaidaCelula,
    TrechoConhecimento,
    em_utc,
    so_finitos,
)


class Entrada(Modelo):
    fila_id: int
    tentativa: int = Field(ge=1)
    caixa_id: int
    mensagem_id: int
    mensagem: Mensagem
    canal: Canal
    falas: list[Fala] = Field(min_length=1, repr=False)
    recentes: list[Mensagem] = Field(default=[], repr=False)
    nome: str | None = Field(default=None, repr=False)
    email: str | None = Field(default=None, repr=False)
    telefone: str | None = Field(default=None, repr=False)
    codigo: str | None = Field(default=None, repr=False)
    produto: str | None = None
    recusas_anteriores: int | None = Field(default=0, ge=0)
    leitura_completa: bool = True
    celula_48h: bool = False
    tem_time: bool = False
    tem_agente: bool = False
    celula_gravada: Celula | None = None
    assinatura: str | None = Field(default=None, repr=False)
    reclassificada: bool = False
    time_do_analista: Celula | None = None
    novas: list[Fala] = Field(default=[], repr=False)
    roteiro: list[str] = Field(default=[], repr=False)
    outras: list[str] = Field(default=[], repr=False)

    @model_validator(mode="after")
    def congelada_na_mensagem(self) -> Entrada:
        fim = self.mensagem.recebida_em
        datas = [fala.em_utc for fala in self.falas] + [m.recebida_em for m in self.recentes]
        if any(data.tzinfo is None for data in (fim, *datas)):
            raise ValueError("toda data da conversa precisa de fuso")
        if any(em_utc(data) > em_utc(fim) for data in datas):
            raise ValueError("a conversa só pode ir até a mensagem atendida")
        return self


MotivoDaGuarda = Literal[
    "duplicada",
    "rajada",
    "rajada_contato",
    "conversa_duplicada",
    "teto_custo",
    "celula_48h",
]


class SaidaGuarda(Modelo):
    barrada: bool
    motivo: MotivoDaGuarda | None = None
    assinatura: str | None = Field(default=None, repr=False)
    original: int | None = None


Falta = Literal["ficha", "rastreio", "resumo"]


class SaidaPedido(Modelo):
    situacao: Literal["encontrado", "ambiguo", "sem_chave", "sem_grupo_na_janela", "indisponivel"]
    pedidos: list[PedidoEncontrado] = []
    ficha: FichaPedido | None = None
    fichas: list[FichaPedido] = []
    rastreios: list[Rastreio] = []
    envios: dict[str, list[Rastreio]] = {}
    nao_consultados: list[Falta] = []
    resumo: Annotated[dict[str, JsonValue] | None, AfterValidator(so_finitos)] = Field(
        default=None, repr=False
    )

    @model_validator(mode="after")
    def so_encontrado_traz_pedido(self) -> SaidaPedido:
        if (self.situacao == "encontrado") != bool(self.pedidos):
            raise ValueError("encontrado exige pedido, e as outras situações não têm pedido")
        if not self.pedidos and (self.ficha or self.fichas or self.rastreios or self.envios):
            raise ValueError("ficha e rastreio só existem com pedido encontrado")
        return self


class Irritacao(Modelo):
    irritacao: int | None = Field(default=None, ge=1, le=5)
    confianca: Confianca
    ameaca_disputa: bool | None = None
    celula: SaidaCelula = SaidaCelula()


class Avaliacao(Modelo):
    risco: Risco
    irritacao: int | None = Field(default=None, ge=1, le=5)
    irritado: bool = False
    celula_lida: bool = False


class SaidaOferta(Modelo):
    oferta: Oferta | None = None
    sem_oferta: Literal["sem_ficha", "motivo", "ja_estornado"] | None = None

    @model_validator(mode="after")
    def oferta_ou_a_razao(self) -> SaidaOferta:
        if bool(self.oferta) == bool(self.sem_oferta):
            raise ValueError("informe a oferta ou a razão de não ter, nunca as duas")
        return self


class PedidoDeTexto(Modelo):
    entrada: Entrada
    classificacao: Classificacao
    pedido: SaidaPedido
    avaliacao: Avaliacao
    oferta: Oferta | None = None
    trechos: list[TrechoConhecimento] = []


class Rascunho(Modelo):
    texto: str | None = Field(default=None, pattern=r"\S", repr=False)
    sem_texto: Literal["so_humano", "falta_dado", "reprovado"] | None = None
    falta: str | None = Field(default=None, repr=False)
    problemas: list[str] = Field(default=[], repr=False)
    valores_conhecidos: frozenset[Decimal] = Field(default=frozenset(), repr=False)

    @model_validator(mode="after")
    def texto_ou_a_razao(self) -> Rascunho:
        if bool(self.texto) == bool(self.sem_texto):
            raise ValueError("informe o texto ou a razão de não ter, nunca os dois")
        return self


class Decisao(Modelo):
    acao: Literal["sugerida", "devolvida_humano", "sem_mudanca"]
    motivo: Literal[
        "ok",
        "so_humano",
        "falta_dado",
        "checagem",
        "sem_confianca",
        "oferta",
        "pedido",
        "aviso",
        "nota_recusada",
        "sem_nota",
        "sem_etiqueta",
    ]


class GravacaoRecusada(Exception):
    pass


class GravacaoIncerta(Exception):
    pass


class EntradaRecusada(Exception):
    pass
