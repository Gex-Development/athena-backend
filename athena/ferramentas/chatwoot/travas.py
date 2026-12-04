import re
import unicodedata
from collections.abc import Mapping, Sequence, Set
from typing import Any, Literal

from pydantic import AliasPath, Field

from athena.eventos.registro import EMAIL
from athena.ferramentas.celula import ATRIBUTO_48H, reconhecer_48h
from athena.ferramentas.chatwoot.modelos import DaApi, Id

type MotivoTrava = Literal[
    "escrita_desligada",
    "caixa_fora_da_lista",
    "conversa_protegida",
    "etiqueta_proibida",
    "etiqueta_desconhecida",
    "atributo_desconhecido",
    "atributo_invalido",
    "dado_pessoal",
    "nota_invalida",
    "nota_sem_mensagem",
    "celula_sem_time",
    "mensagem_publica",
]
CLASSIFICACAO = {"ia_motivo", "ia_submotivo", "ia_celula", "ia_risco", "ia_prioridade"}
ATRIBUTOS = frozenset(CLASSIFICACAO | {"ia_irritacao", "ia_confianca", "ia_pedidos"})
MAX_ATRIBUTO = 200
MAIOR_NUMERO = 10**15
ETIQUETAS = frozenset(
    {
        "athena-ai",
        "ia-sugeriu",
        "ia-enviou",
        "ia-barrada",
        "ia-fraude",
        "sms",
        "email",
        "duplicado",
    }
)
ETIQUETAS_PROIBIDAS = frozenset({"humano", "paginaobrigado"})
MAX_NOTA = 5_000
MIN_CODIGO = 8
FORA_DA_NOTA = ("mention://", "{{", "{%")
FORA_DO_BANCO = re.compile(r"[\x00\ud800-\udfff]")
DATA = re.compile(
    r"(?<![\d+])(?:(?:19|20)\d\d([-/.])[01]?\d\1[0-3]?\d"
    r"|[0-3]?\d([-/.])[0-3]?\d\2(?:19|20)\d\d)(?!\d)"
)
SEPARADOR = r"[\s\u2010-\u2015\u2212._/\\|()-]"
CADEIA = re.compile(rf"(?:[+(]\s*)*\d+(?:{SEPARADOR}+\d+)*")


class TravaChatwoot(Exception):
    def __init__(self, motivo: MotivoTrava) -> None:
        super().__init__(f"escrita no Chatwoot recusada: {motivo}")
        self.motivo = motivo


class Alvo(DaApi):
    conversa: Id = Field(validation_alias="id")
    conta: Id = Field(validation_alias="account_id")
    caixa: Id = Field(validation_alias="inbox_id")
    time: Id | None = Field(None, validation_alias=AliasPath("meta", "team", "id"))
    responsavel: Id | None = Field(None, validation_alias=AliasPath("meta", "assignee", "id"))
    atributos: dict[str, Any] = Field(validation_alias="custom_attributes", repr=False)
    etiquetas: tuple[str, ...] = Field(validation_alias="labels", repr=False)


def _forma_de_telefone(cadeia: str) -> bool:
    grupos = [len(grupo) for grupo in re.findall(r"\d+", cadeia)]
    total, maior = sum(grupos), max(grupos)
    if len(grupos) == 1 or maior < 3:
        return total >= 10 and (maior != 2 or cadeia[0] in "+(0")
    return total >= 9


def _comum(texto: str) -> str:
    normal = unicodedata.normalize("NFKC", texto)
    return "".join(c for c in normal if unicodedata.category(c) not in ("Cf", "Mn", "Me"))


def _conferir_dado_pessoal(comum: str, com_telefone: bool = True) -> None:
    cadeias = CADEIA.findall(DATA.sub(",", comum)) if com_telefone else []
    if EMAIL.search(comum.replace("%40", "@")) or any(map(_forma_de_telefone, cadeias)):
        raise TravaChatwoot("dado_pessoal")


def _proibida(etiqueta: str) -> bool:
    simples = unicodedata.normalize("NFKD", etiqueta).casefold()
    return re.sub(r"[^a-z0-9]", "", simples) in ETIQUETAS_PROIBIDAS


def conferir_alvo(
    alvo: Alvo, conta: int, caixas: frozenset[int], etiquetas_48h: Set[str] = frozenset()
) -> None:
    if alvo.conta != conta or alvo.caixa not in caixas:
        raise TravaChatwoot("caixa_fora_da_lista")
    if any(map(_proibida, alvo.etiquetas)):
        raise TravaChatwoot("conversa_protegida")
    if reconhecer_48h((), alvo.etiquetas, alvo.atributos.get(ATRIBUTO_48H), etiquetas_48h):
        raise TravaChatwoot("conversa_protegida")


def conferir_etiquetas(etiquetas: Sequence[str]) -> None:
    textos = isinstance(etiquetas, list | tuple) and all(isinstance(e, str) for e in etiquetas)
    if textos and any(map(_proibida, etiquetas)):
        raise TravaChatwoot("etiqueta_proibida")
    if not textos or not ETIQUETAS.issuperset(etiquetas):
        raise TravaChatwoot("etiqueta_desconhecida")


def _texto_do_atributo(valor: object) -> str:
    if isinstance(valor, int | float) and abs(valor) < MAIOR_NUMERO:
        return str(int(valor))
    texto = "" if valor is None else valor
    if not isinstance(texto, str) or len(texto) > MAX_ATRIBUTO or FORA_DO_BANCO.search(texto):
        raise TravaChatwoot("atributo_invalido")
    return texto


def conferir_atributos(atributos: Mapping[str, object]) -> None:
    if not isinstance(atributos, Mapping) or not ATRIBUTOS.issuperset(atributos):
        raise TravaChatwoot("atributo_desconhecido")
    for chave, valor in atributos.items():
        comum = _comum(_texto_do_atributo(valor))
        _conferir_dado_pessoal(comum, com_telefone=chave != "ia_pedidos")


def conferir_nota(texto: str, do_caso: Sequence[str] = ()) -> None:
    comum = _comum(texto) if isinstance(texto, str) and len(texto) <= MAX_NOTA else ""
    proibida = any(marca in comum.lower() for marca in FORA_DA_NOTA)
    if not comum.strip() or proibida or FORA_DO_BANCO.search(comum):
        raise TravaChatwoot("nota_invalida")
    for codigo in (c for c in do_caso if len(c) >= MIN_CODIGO):
        comum = re.sub(rf"(?<![^\W_]){re.escape(codigo)}(?![^\W_])", " ", comum)
    _conferir_dado_pessoal(comum)
