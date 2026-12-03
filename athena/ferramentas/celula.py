import unicodedata
from collections.abc import Iterable, Set

CODIGOS_48H = ("RCV48H", "SSLM48H", "SDT48H", "GMT48H")
ETIQUETA_48H = "time-48h"
ATRIBUTO_48H = "celula_48h_codigo"
MOTIVO_DE_ACOMPANHAMENTO = "acompanhamento_reembolso"
SUBMOTIVOS_DE_QUEM_DEVOLVEU = frozenset(
    {"informa_devolucao", "reembolso_nao_recebido", "reembolso_menor"}
)


def simples(etiqueta: str) -> str:
    normal = unicodedata.normalize("NFKD", etiqueta).casefold()
    return "".join(letra for letra in normal if letra.isascii() and letra.isalnum())


def preenchido(valor: object) -> bool:
    return bool(valor) and bool(str(valor).strip())


def cita_codigo_48h(texto: str) -> bool:
    maiusculo = unicodedata.normalize("NFKC", texto).upper()
    return any(codigo in maiusculo for codigo in CODIGOS_48H)


def reconhecer_48h(
    textos: Iterable[str],
    etiquetas: Iterable[str],
    codigo: object = None,
    etiquetas_48h: Set[str] = frozenset(),
) -> bool:
    conhecidas = {simples(etiqueta) for etiqueta in (ETIQUETA_48H, *etiquetas_48h)} - {""}
    com_etiqueta = any(simples(etiqueta) in conhecidas for etiqueta in etiquetas)
    return preenchido(codigo) or com_etiqueta or any(map(cita_codigo_48h, textos))


def ja_devolveu(motivo: str | None, submotivo: str | None) -> bool:
    return motivo == MOTIVO_DE_ACOMPANHAMENTO and submotivo in SUBMOTIVOS_DE_QUEM_DEVOLVEU


def devolucao_nao_lida(motivo: str | None, submotivo: str | None) -> bool:
    return motivo == MOTIVO_DE_ACOMPANHAMENTO and not submotivo
