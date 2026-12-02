import httpx
from pydantic import BaseModel
from sqlalchemy import Engine

from athena.config.cifra import SegredoCifrado, SegredoIlegivel, cifrar, decifrar
from athena.config.painel import ConfiguracaoInvalida, gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.planilhas.google import TOKEN, ErroGoogle, ler_planilha, pedir

ESCOPOS = (
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
)
ESCOPO = " ".join(ESCOPOS)
CHAVE = "integracao.planilhas"
ILEGIVEL = (ConfiguracaoInvalida, SegredoIlegivel)
CHAVE_DA_SELECAO = "planilhas"
SEM_TITULO = (KeyError, TypeError, ValueError)


class Selecao(BaseModel):
    planilhas: dict[str, str] = {}


def do_cliente(settings: Settings, **campos: str) -> dict[str, str | None]:
    campos["client_id"] = settings.planilhas_client_id
    return campos | {"client_secret": settings.planilhas_client_secret}


def conectar(
    settings: Settings, engine: Engine, http: httpx.Client, codigo: str, retorno: str, por: str
) -> None:
    pedido = do_cliente(
        settings, grant_type="authorization_code", code=codigo, redirect_uri=retorno
    )
    dados = pedir(http, "POST", TOKEN, data=pedido)
    if not dados.get("refresh_token"):
        raise ErroGoogle(0, "sem_token")
    concedidos = dados.get("scope")
    if concedidos is not None and not set(ESCOPOS) <= set(str(concedidos).split()):
        raise ErroGoogle(0, "escopo")
    segredo = cifrar(settings.integrations_key, CHAVE, dados["refresh_token"])
    gravar_configuracao(engine, CHAVE, segredo, por)


def token_de_acesso(settings: Settings, engine: Engine, http: httpx.Client) -> str:
    try:
        guardado = ler_configuracao(engine, CHAVE, SegredoCifrado)
        if guardado is None:
            raise ErroGoogle(0, "desconectada")
        renovacao = decifrar(settings.integrations_key, CHAVE, guardado)
    except ILEGIVEL:
        raise ErroGoogle(0, "ilegivel") from None
    pedido = do_cliente(settings, grant_type="refresh_token", refresh_token=renovacao)
    token = pedir(http, "POST", TOKEN, data=pedido).get("access_token")
    if not token:
        raise ErroGoogle(0, "bad_response")
    return str(token)


def ler_selecao(engine: Engine) -> dict[str, str]:
    guardada = ler_configuracao(engine, CHAVE_DA_SELECAO, Selecao)
    return guardada.planilhas if guardada else {}


def ligar_planilhas(
    settings: Settings, engine: Engine, http: httpx.Client, ids: list[str], por: str
) -> Selecao:
    token = token_de_acesso(settings, engine, http) if ids else ""
    campos = [("fields", "properties(title)")]
    lidas = {id: ler_planilha(http, token, id, campos) for id in dict.fromkeys(ids)}
    try:
        selecao = Selecao(planilhas={id: li["properties"]["title"] for id, li in lidas.items()})
    except SEM_TITULO:
        raise ErroGoogle(0, "bad_response") from None
    gravar_configuracao(engine, CHAVE_DA_SELECAO, selecao, por)
    return selecao
