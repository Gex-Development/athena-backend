import json
import math
import time
from collections.abc import Mapping
from typing import Any

import httpx

URL_BASE = "https://openrouter.ai/api"
PROVEDOR_ZDR = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
FORA_DO_FORMATO = (KeyError, TypeError, ValueError, OverflowError, RecursionError)
TRANSITORIOS = {429, 500, 502, 503, 504, 520, 522, 524, 529}
SINAIS_DE_ZDR = ("data policy", "zero data retention")
ANTES_DE_ENVIAR = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
MAIOR_PAUSA = 30
MENOR_ESPERA = 1


class ErroModelo(Exception):
    pass


class ErroChave(ErroModelo):
    pass


class ErroFormato(ErroModelo):
    pass


class ErroEstadoGrande(ErroModelo):
    pass


class ErroTempo(ErroModelo):
    pass


class ErroBloqueante(ErroModelo):
    pass


class ErroZDR(ErroBloqueante):
    pass


class ErroSemSaldo(ErroBloqueante):
    pass


def falha_do(status: int, corpo: str) -> ErroModelo:
    if status == 402 or (status == 403 and "limit" in corpo):
        return ErroSemSaldo(f"HTTP {status}: sem saldo ou limite da chave no OpenRouter")
    if any(sinal in corpo for sinal in SINAIS_DE_ZDR):
        return ErroZDR(f"HTTP {status}: nenhum provedor cumpre ZDR")
    if "max_tokens_exceeded" in corpo:
        return ErroEstadoGrande(f"HTTP {status}: texto maior que o limite do modelo")
    return ErroModelo(f"HTTP {status}")


def pausa(resposta: httpx.Response, tentativa: int) -> float:
    pedida = resposta.headers.get("retry-after", "")
    return min(int(pedida[:9]), MAIOR_PAUSA) if pedida.isdecimal() else 2 * tentativa


def pausou(segundos: float, fim: float) -> bool:
    if fim - time.monotonic() < segundos + MENOR_ESPERA:
        return False
    time.sleep(segundos)
    return fim - time.monotonic() >= MENOR_ESPERA


def tentar(
    http: httpx.Client, pedido: dict[str, Any], tentativas: int, espera: float, fim: float
) -> httpx.Response:
    for n in range(1, tentativas + 1):
        try:
            resposta = http.post(**pedido, timeout=min(espera, fim - time.monotonic()))
        except httpx.RequestError as falha:
            if n == tentativas or not isinstance(falha, ANTES_DE_ENVIAR) or not pausou(3 * n, fim):
                raise ErroModelo(f"sem resposta do modelo: {type(falha).__name__}") from None
            continue
        if resposta.status_code not in TRANSITORIOS or n == tentativas:
            return resposta
        if not pausou(pausa(resposta, n), fim):
            return resposta
    raise ErroModelo("nenhuma tentativa foi feita")


def erro_no_corpo(dados: dict[str, Any], status: int) -> ErroModelo:
    erro = dados["error"]
    codigo = erro.get("code") if isinstance(erro, dict) else None
    return falha_do(codigo if isinstance(codigo, int) else status, str(erro)[:2000].lower())


def custo_informado(uso: Mapping[str, Any]) -> float | None:
    try:
        valor = float(str(uso.get("cost")))
    except ValueError:
        return None
    return valor if 0 <= valor < math.inf else None


def enviar(
    caminho: str,
    corpo: dict[str, Any],
    *,
    chave: str | None,
    cliente: httpx.Client | None = None,
    tentativas: int = 4,
    espera: float = 120,
    prazo: float | None = None,
) -> dict[str, Any]:
    if not chave:
        raise ErroChave("falta a chave do OpenRouter")
    seguro = {**corpo, "provider": {**corpo.get("provider", {}), **PROVEDOR_ZDR}}
    legivel = json.loads(json.dumps(seguro, ensure_ascii=False).encode("utf-8", "replace"))
    autorizacao = {"Authorization": f"Bearer {chave}"}
    pedido = {"url": f"{URL_BASE}{caminho}", "json": legivel, "headers": autorizacao}
    fim = float("inf") if prazo is None else prazo
    if not fim - time.monotonic() >= MENOR_ESPERA:
        raise ErroTempo("acabou o tempo para falar com o modelo")
    http = cliente or httpx.Client()
    try:
        resposta = tentar(http, pedido, tentativas, espera, fim)
    finally:
        if cliente is None:
            http.close()
    if resposta.status_code == 401:
        raise ErroChave("HTTP 401")
    if resposta.status_code >= 400:
        raise falha_do(resposta.status_code, resposta.text[:2000].lower())
    try:
        dados = resposta.json()
    except ValueError:
        raise ErroFormato("a resposta do modelo não é JSON") from None
    if not isinstance(dados, dict):
        raise ErroFormato("a resposta do modelo não é um objeto")
    if dados.get("error"):
        raise erro_no_corpo(dados, resposta.status_code)
    return dados


def consumo_do_dia(chave: str | None, cliente: httpx.Client | None = None) -> float:
    if not chave:
        raise ErroModelo("falta a chave do OpenRouter")
    if not chave.isascii():
        raise ErroModelo("a chave do OpenRouter tem caractere inválido")
    pedido = {"url": f"{URL_BASE}/v1/key", "headers": {"Authorization": f"Bearer {chave}"}}
    http = cliente or httpx.Client()
    try:
        resposta = http.get(**pedido, timeout=20, follow_redirects=False)
    except httpx.RequestError as falha:
        raise ErroModelo(f"sem resposta do OpenRouter: {type(falha).__name__}") from None
    finally:
        if cliente is None:
            http.close()
    if resposta.status_code >= 400:
        raise falha_do(resposta.status_code, resposta.text[:2000].lower())
    try:
        valor = resposta.json()["data"]["usage_daily"] if resposta.is_success else None
        consumo = float(valor) if type(valor) in (int, float) else -1.0
    except FORA_DO_FORMATO:
        consumo = -1.0
    if not 0 <= consumo < float("inf"):
        raise ErroFormato("o OpenRouter não informou o consumo do dia")
    return consumo
