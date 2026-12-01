import time
from collections.abc import Callable, Container
from typing import Any, NamedTuple

import httpx

from athena.guarda.busca import MAX_PDF, MAX_TEXTO, MB, Baixado, Tipo
from athena.planilhas.google import ErroGoogle, baixar, pedir

ARQUIVOS = "https://www.googleapis.com/drive/v3/files/"
CAMPOS = "id,name,mimeType,size,trashed"
GOOGLE_APPS = "application/vnd.google-apps."
DOCUMENTO, APRESENTACAO = f"{GOOGLE_APPS}document", f"{GOOGLE_APPS}presentation"
PLANILHA, PASTA = f"{GOOGLE_APPS}spreadsheet", f"{GOOGLE_APPS}folder"
PDF, HTML, TEXTO_SIMPLES = "application/pdf", "text/html", "text/plain"
TEXTOS = (HTML, TEXTO_SIMPLES, "text/markdown", "text/csv")
MAX_EXPORTADO = 12 * MB
MAX_NOME = 200
PRAZO, PAUSA = 30.0, 0.5
GRANDE_DEMAIS = ("too_large", "exportSizeLimitExceeded")
E_PASTA = (
    "Isso é uma pasta do Drive, não um arquivo. Informe o link (ou o ID) do arquivo que está "
    "dentro dela."
)
SO_O_TEXTO = (
    "Documento grande (muitas imagens): a Athena leu só o texto dele; os links do documento podem "
    "não aparecer."
)


class DriveRecusado(Exception):
    pass


class Arquivo(NamedTuple):
    nome: str
    tipo: str
    baixado: Baixado
    aviso: str = ""


def de_novo[T](usar: Callable[[], T]) -> T:
    try:
        return usar()
    except ErroGoogle as falha:
        if falha.status < 500 and falha.status != 429 and falha.motivo != "network":
            raise
    time.sleep(PAUSA)
    return usar()


class Drive:
    def __init__(self, http: httpx.Client, token: str) -> None:
        self.http = http
        self.cabecalhos = {"Authorization": f"Bearer {token}"}

    def corpo(self, caminho: str, teto: int, **parametros: str) -> bytes:
        parametros["supportsAllDrives"] = "true"
        url = ARQUIVOS + caminho
        pedido = {"params": parametros, "headers": self.cabecalhos, "timeout": PRAZO}
        return de_novo(lambda: baixar(self.http, url, teto, **pedido))

    def dados(self, id: str) -> dict[str, Any]:
        parametros = {"fields": CAMPOS, "supportsAllDrives": "true"}
        pedido = {"params": parametros, "headers": self.cabecalhos}
        return de_novo(lambda: pedir(self.http, "GET", ARQUIVOS + id, **pedido))

    def exportar(self, id: str, mime: str, teto: int) -> bytes:
        return self.corpo(f"{id}/export", teto, mimeType=mime)

    def documento(self, id: str) -> tuple[bytes, str, str]:
        try:
            return self.exportar(id, HTML, MAX_EXPORTADO), HTML, ""
        except ErroGoogle as falha:
            if falha.motivo not in GRANDE_DEMAIS:
                raise
        return self.exportar(id, TEXTO_SIMPLES, MAX_TEXTO), TEXTO_SIMPLES, SO_O_TEXTO

    def abrir(self, id: str, ligadas: Container[str]) -> Arquivo:
        dados = self.dados(id)
        nome, mime = str(dados.get("name") or "")[:MAX_NOME], str(dados.get("mimeType") or "")
        if motivo := recusa(id, nome, mime, dados, ligadas):
            raise DriveRecusado(motivo)
        endereco, aviso = f"https://drive.google.com/file/d/{id}/view", ""
        if mime == PDF:
            return Arquivo(nome, "pdf", Baixado(endereco, "pdf", self.arquivo(id, nome, MAX_PDF)))
        if mime == DOCUMENTO:
            tipo, endereco = "documento", f"https://docs.google.com/document/d/{id}/"
            corpo, mime, aviso = self.documento(id)
        elif mime == APRESENTACAO:
            tipo, mime = "apresentacao", TEXTO_SIMPLES
            corpo = self.exportar(id, TEXTO_SIMPLES, MAX_TEXTO)
        else:
            lido: Tipo = "html" if mime == HTML else "texto"
            corpo = self.arquivo(id, nome, MAX_TEXTO)
            return Arquivo(nome, "texto", Baixado(endereco, lido, corpo, mime))
        lido = "html" if mime == HTML else "texto"
        return Arquivo(nome, tipo, Baixado(endereco, lido, corpo, f"{mime}; charset=utf-8"), aviso)

    def arquivo(self, id: str, nome: str, teto: int) -> bytes:
        try:
            return self.corpo(id, teto, alt="media")
        except ErroGoogle as falha:
            if falha.motivo != "too_large":
                raise
            limite = f"passa do limite de {teto // MB} MB e não foi aberto"
            raise DriveRecusado(f'O arquivo "{nome}" {limite}.') from None


def recusa(id: str, nome: str, mime: str, dados: dict[str, Any], ligadas: Container[str]) -> str:
    if dados.get("trashed"):
        return f'O arquivo "{nome}" está na lixeira do Drive.'
    if mime == PASTA:
        return E_PASTA
    if mime == PLANILHA and id in ligadas:
        return f'"{nome}" é uma planilha ligada: leia com planilha_ler ou planilha_buscar.'
    if mime == PLANILHA:
        return f'"{nome}" é uma planilha do Google que não está ligada. Avise o analista.'
    if mime not in (PDF, DOCUMENTO, APRESENTACAO, *TEXTOS):
        return (
            f'O arquivo "{nome}" é de um tipo que a Athena ainda não lê '
            f"({mime[:80] or 'desconhecido'}). Ela lê PDF, Documentos e Apresentações Google, "
            "texto e páginas."
        )
    return ""
