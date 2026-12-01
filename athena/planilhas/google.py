import json
import re
from collections.abc import Sequence
from functools import cache
from typing import Any

import httpx

TOKEN = "https://oauth2.googleapis.com/token"
PLANILHAS = "https://sheets.googleapis.com/v4/spreadsheets/"
PRAZO = 20.0
TETO = 12 * 1024 * 1024
MOTIVO = re.compile(r"[A-Za-z_]{1,60}")
RECUSAS_DO_CLIENTE = ("invalid_client", "unauthorized_client", "deleted_client")
COTA = ("rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED", "RESOURCE_EXHAUSTED")
SEM_ESCOPO = ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT")
API_DESLIGADA = ("accessNotConfigured", "SERVICE_DISABLED")
NAO_NATIVA = ("failedPrecondition", "FAILED_PRECONDITION")
LIMITE_DO_GOOGLE = "O Google limitou as leituras (cota por minuto). Tente de novo em um minuto."
SEM_PERMISSAO = "Falta a permissão de ler planilhas ou o Drive. Reconecte e permita as duas."
POR_MOTIVO = {
    "desconectada": "A integração Planilhas não está conectada agora.",
    "ilegivel": "A autorização guardada não abre com a chave atual. Reconecte.",
    "invalid_grant": (
        "O Google expirou a autorização. Reconecte. Se isso se repetir a cada 7 dias, a tela de "
        "consentimento do Google Cloud está em modo de teste: deixe-a como Interna (Google "
        "Workspace) ou publique o app."
    ),
    "too_large": "Esta parte tem texto demais. Peça para dividir a aba ou encurtar as células.",
    "sem_token": "O Google não mandou a autorização permanente. Reconecte.",
    "escopo": SEM_PERMISSAO,
    "bad_response": "O Google respondeu fora do formato esperado. Tente de novo.",
    **dict.fromkeys(
        RECUSAS_DO_CLIENTE,
        "O Google recusou o Client ID ou o Client Secret (o cliente OAuth foi apagado ou o segredo "
        "foi trocado no Google Cloud). Corrija a credencial e reconecte.",
    ),
    **dict.fromkeys(SEM_ESCOPO, SEM_PERMISSAO),
    **dict.fromkeys(COTA, LIMITE_DO_GOOGLE),
    **dict.fromkeys(
        API_DESLIGADA,
        "A API do Google Sheets ou do Drive não está ativada no Google Cloud. Ative-a e tente de "
        "novo.",
    ),
    **dict.fromkeys(
        NAO_NATIVA,
        "Este arquivo não é uma planilha nativa do Google (é um Excel?). Converta para ler.",
    ),
}
POR_STATUS = {
    0: "O Google não respondeu. Tente de novo em instantes.",
    401: "O Google recusou a autorização. Reconecte a integração Planilhas.",
    403: "A conta do Google conectada não tem acesso a este arquivo.",
    404: "Arquivo não encontrado no Google: foi apagado ou a conta conectada perdeu o acesso.",
    429: LIMITE_DO_GOOGLE,
}


class ErroGoogle(Exception):
    def __init__(self, status: int, motivo: str) -> None:
        self.status = status
        self.motivo = motivo if MOTIVO.fullmatch(motivo) else "error"
        super().__init__(f"Google: HTTP {status}, {self.motivo}")

    @property
    def mensagem(self) -> str:
        if self.status >= 500:
            return "O Google está instável agora. Tente de novo em instantes."
        recusada = "O Google recusou a leitura deste arquivo."
        return POR_MOTIVO.get(self.motivo) or POR_STATUS.get(self.status, recusada)


@cache
def get_http() -> httpx.Client:
    return httpx.Client(trust_env=False)


def motivo_do_corpo(dados: Any) -> str:
    erro = dados.get("error") if isinstance(dados, dict) else None
    if not isinstance(erro, dict):
        return str(erro or "error")
    itens = [*erro.get("errors", []), *erro.get("details", [])]
    motivos = [item["reason"] for item in itens if item.get("reason")]
    return str(motivos[0] if motivos else erro.get("status"))


def receber(
    http: httpx.Client, metodo: str, url: str, teto: int, **pedido: Any
) -> tuple[int, bytes]:
    corpo = bytearray()
    try:
        with http.stream(metodo, url, **{"timeout": PRAZO} | pedido) as resposta:
            for pedaco in resposta.iter_bytes():
                corpo += pedaco
                if len(corpo) > teto:
                    raise ErroGoogle(0, "too_large")
    except httpx.HTTPError:
        raise ErroGoogle(0, "network") from None
    return resposta.status_code, bytes(corpo)


def do_json(corpo: bytes) -> Any:
    try:
        return json.loads(corpo)
    except ValueError:
        return None


def pedir(http: httpx.Client, metodo: str, url: str, **pedido: Any) -> dict[str, Any]:
    status, corpo = receber(http, metodo, url, TETO, **pedido)
    dados = do_json(corpo)
    if status != 200:
        raise ErroGoogle(status, motivo_do_corpo(dados))
    if not isinstance(dados, dict):
        raise ErroGoogle(0, "bad_response")
    return dados


def baixar(http: httpx.Client, url: str, teto: int, **pedido: Any) -> bytes:
    status, corpo = receber(http, "GET", url, teto, **pedido)
    if status != 200:
        raise ErroGoogle(status, motivo_do_corpo(do_json(corpo)))
    return corpo


def ler_planilha(
    http: httpx.Client, token: str, id: str, parametros: Sequence[tuple[str, str]]
) -> dict[str, Any]:
    cabecalhos = {"Authorization": f"Bearer {token}"}
    return pedir(http, "GET", PLANILHAS + id, params=list(parametros), headers=cabecalhos)
