import httpx
from sqlalchemy import Engine

from athena.config.cifra import SegredoCifrado, SegredoIlegivel, cifrar, decifrar
from athena.config.painel import ConfiguracaoInvalida, gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.planilhas.google import TOKEN, ErroGoogle, pedir

ESCOPO = "https://www.googleapis.com/auth/spreadsheets.readonly"
CHAVE = "integracao.planilhas"
ILEGIVEL = (ConfiguracaoInvalida, SegredoIlegivel)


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
    if (concedidos := dados.get("scope")) is not None and ESCOPO not in str(concedidos).split():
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
