import json
import logging
import math
import re
import time
from collections.abc import Mapping
from contextlib import closing, suppress
from functools import cache
from typing import Any

import httpx

from athena.config.logs import proteger_logs
from athena.config.settings import Settings
from athena.ferramentas.chatwoot.rotas import (
    FalhaChatwoot,
    Prazo,
    Rota,
    achar_rota,
    falha_do_status,
)

logger = logging.getLogger("athena.chatwoot")

ENDERECO = re.compile(r"(?ai)https?://[\w-]{1,63}(\.[\w-]{1,63})*(:[1-9]\d{0,4})?(/[\w-]+)*")
TOKEN = re.compile(r"[!-~]+")
REPETE = {429, 502, 503, 504}
QUEDAS = (httpx.NetworkError, httpx.RemoteProtocolError)
ESPERA_PADRAO, ESPERA_MAXIMA = 0.5, 2.0
CABECALHOS = {"user-agent": "athena", "accept-encoding": "identity"}
TETOS = {"pool": 3, "connect": 3, "write": 5, "read": 8}
LIMITE_BYTES = 5_000_000
INVALIDO = (ValueError, TypeError, RecursionError, httpx.InvalidURL)

type Params = Mapping[str, str | int] | None
type Corpo = dict[str, object] | None


@cache
def http_do_processo() -> httpx.Client:
    limites = httpx.Limits(max_connections=8, max_keepalive_connections=4)
    return httpx.Client(trust_env=False, limits=limites)


def _endereco_valido(url: str) -> bool:
    with suppress(*INVALIDO):
        return bool(ENDERECO.fullmatch(url)) and (httpx.URL(url).port or 1) <= 65_535
    return False


def _ler(conteudo: bytes) -> Any:
    with suppress(*INVALIDO):
        dados = json.loads(conteudo)
        json.dumps(dados, allow_nan=False)
        if isinstance(dados, dict | list):
            return dados
    raise FalhaChatwoot("resposta_invalida")


def _completa(conteudo: bytes) -> bool:
    with suppress(FalhaChatwoot):
        _ler(conteudo)
        return True
    return False


def _espera_pedida(resposta: httpx.Response) -> float:
    if resposta.status_code not in REPETE:
        return math.inf
    pedida = resposta.headers.get("retry-after")
    if pedida is None:
        return ESPERA_PADRAO
    return float(pedida) if pedida.isdecimal() else math.inf


class Transporte:
    def __init__(
        self, settings: Settings, rotas: tuple[Rota, ...], http: httpx.Client | None = None
    ) -> None:
        proteger_logs()
        url = (settings.chatwoot_api_url or "").rstrip("/")
        seguro = not settings.producao or url.lower().startswith("https://")
        conferidas = {
            "ATHENA_CHATWOOT_API_URL": seguro and _endereco_valido(url),
            "ATHENA_CHATWOOT_CONTA": (settings.chatwoot_conta or 0) > 0,
            "ATHENA_CHATWOOT_API_TOKEN": TOKEN.fullmatch(settings.chatwoot_api_token or ""),
        }
        if faltam := [nome for nome, valida in conferidas.items() if not valida]:
            logger.error("Chatwoot: variável ausente ou inválida: %s", ", ".join(faltam))
            raise FalhaChatwoot("sem_configuracao")
        self.conta = settings.chatwoot_conta
        self._base = f"{url}/api/v1"
        self._acesso = CABECALHOS | {"api_access_token": settings.chatwoot_api_token}
        self._rotas = rotas
        self._http = http or http_do_processo()
        self._http.event_hooks = {"response": [lambda lida: lida.headers.pop("location", None)]}

    def pedir(
        self, metodo: str, caminho: str, prazo: Prazo, *, params: Params = None, corpo: Corpo = None
    ) -> Any:
        rota = achar_rota(self._rotas, metodo, caminho, corpo)
        base = f"{self._base}/accounts/{self.conta}" if rota.na_conta else self._base
        inicio = time.monotonic()
        resultado = "erro inesperado"
        try:
            pedido = self._montar(metodo, base + caminho, params, corpo)
            dados = self._com_repeticao(pedido, prazo)
            resultado = "ok"
            return dados
        except FalhaChatwoot as falha:
            resultado = str(falha)
            raise
        finally:
            ms = int((time.monotonic() - inicio) * 1000)
            logger.info("%s %s %s %d ms", metodo, rota.modelo, resultado, ms)

    def _montar(self, metodo: str, url: str, params: Params, corpo: Corpo) -> httpx.Request:
        if metodo == "GET" or not params:
            with suppress(*INVALIDO):
                return httpx.Request(metodo, url, params=params, json=corpo, headers=self._acesso)
        raise FalhaChatwoot("rota_recusada")

    def _com_repeticao(self, pedido: httpx.Request, prazo: Prazo) -> Any:
        for ultima in (pedido.method != "GET", True):
            try:
                resposta, conteudo = self._enviar(pedido, prazo)
                falha, espera = falha_do_status(resposta.status_code), _espera_pedida(resposta)
            except httpx.HTTPError as erro:
                tempo = isinstance(erro, httpx.TimeoutException)
                falha = FalhaChatwoot("tempo" if tempo else "indisponivel")
                espera = ESPERA_PADRAO if isinstance(erro, QUEDAS) else math.inf
            if falha is None:
                return _ler(conteudo)
            if ultima or espera > ESPERA_MAXIMA or espera >= prazo.restante():
                raise falha
            time.sleep(espera)

    def _enviar(self, pedido: httpx.Request, prazo: Prazo) -> tuple[httpx.Response, bytes]:
        restante = prazo.restante()
        if restante <= 0:
            raise FalhaChatwoot("tempo")
        pedido.extensions["timeout"] = {nome: min(teto, restante) for nome, teto in TETOS.items()}
        with closing(self._http.send(pedido, stream=True, follow_redirects=False)) as resposta:
            conteudo = bytearray()
            if resposta.is_success:
                for parte in resposta.stream:
                    conteudo += parte
                    if len(conteudo) > LIMITE_BYTES:
                        raise FalhaChatwoot("resposta_invalida")
                    if prazo.restante() <= 0:
                        if pedido.method == "GET" or not _completa(bytes(conteudo)):
                            raise FalhaChatwoot("tempo")
                        break
            return resposta, bytes(conteudo)
