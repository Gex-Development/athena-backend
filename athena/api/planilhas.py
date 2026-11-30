import logging
import secrets
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from athena.api.auth import GOOGLE_AUTH, Usuario, erro, exigir_admin
from athena.config.banco import get_engine
from athena.config.painel import ConfiguracaoInvalida
from athena.config.settings import Settings, get_settings
from athena.planilhas.acesso import ESCOPO, Selecao, conectar, ligar_planilhas
from athena.planilhas.google import ErroGoogle, get_http

PREFIXO = "/v1/integracoes/planilhas"
MAX_PLANILHAS = 5
COOKIE_STATE = "athena_planilhas_state"
FALHA_AO_GRAVAR = (ConfiguracaoInvalida, SQLAlchemyError)

logger = logging.getLogger("athena.planilhas")
router = APIRouter(prefix=PREFIXO)
Admin = Annotated[Usuario, Depends(exigir_admin)]
Banco = Annotated[Engine, Depends(get_engine)]
Http = Annotated[httpx.Client, Depends(get_http)]
IdDaPlanilha = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{25,128}$")]


class PedidoDeSelecao(BaseModel):
    planilhas: list[IdDaPlanilha] = Field(max_length=MAX_PLANILHAS)


def exigir_cliente(_: Admin, settings: Annotated[Settings, Depends(get_settings)]) -> Settings:
    if not settings.planilhas_configuradas:
        raise erro(409, "Falta configurar o cliente das planilhas.", "nao_configurada")
    return settings


Configurada = Annotated[Settings, Depends(exigir_cliente)]


def url_de_retorno(settings: Settings) -> str:
    return f"{settings.url_publica.rstrip('/')}{PREFIXO}/callback"


@router.get("/iniciar")
def iniciar(settings: Configurada) -> RedirectResponse:
    state = secrets.token_urlsafe(32)
    parametros = {
        "client_id": settings.planilhas_client_id,
        "redirect_uri": url_de_retorno(settings),
        "response_type": "code",
        "scope": ESCOPO,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    resposta = RedirectResponse(f"{GOOGLE_AUTH}?{urlencode(parametros)}", status_code=302)
    resposta.set_cookie(
        COOKIE_STATE,
        state,
        max_age=600,
        path=PREFIXO,
        httponly=True,
        secure=settings.producao,
        samesite="lax",
    )
    return resposta


@router.get("/callback")
def callback(
    admin: Admin,
    settings: Configurada,
    engine: Banco,
    http: Http,
    code: Annotated[str, Query(max_length=4096)] = "",
    state: Annotated[str, Query(max_length=200)] = "",
    error: Annotated[str, Query(max_length=200)] = "",
    athena_planilhas_state: Annotated[str, Cookie()] = "",
) -> RedirectResponse:
    if not state or not secrets.compare_digest(state.encode(), athena_planilhas_state.encode()):
        raise erro(400, "Autorização inválida. Comece de novo.", "bad_request")
    try:
        if error or not code:
            raise ErroGoogle(0, error or "sem_codigo")
        conectar(settings, engine, http, code, url_de_retorno(settings), admin.email)
        resultado = {"planilhas": "ok"}
    except ErroGoogle as falha:
        logger.warning("A autorização das planilhas falhou: %s", falha)
        resultado = {"planilhas": "erro", "motivo": falha.motivo}
    except FALHA_AO_GRAVAR as falha:
        logger.error("A autorização das planilhas não foi gravada (%s)", type(falha).__name__)
        resultado = {"planilhas": "erro", "motivo": "gravacao"}
    destino = f"{settings.url_publica.rstrip('/')}/?{urlencode(resultado)}"
    resposta = RedirectResponse(destino, status_code=302)
    resposta.delete_cookie(COOKIE_STATE, path=PREFIXO)
    return resposta


@router.put("")
def escolher(
    admin: Admin, settings: Configurada, engine: Banco, http: Http, pedido: PedidoDeSelecao
) -> Selecao:
    try:
        return ligar_planilhas(settings, engine, http, pedido.planilhas, admin.email)
    except ErroGoogle as falha:
        raise erro(409, falha.mensagem, "google_error") from None
