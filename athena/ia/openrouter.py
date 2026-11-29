import time
from collections.abc import Mapping
from typing import Any

import httpx

URL_BASE = "https://openrouter.ai/api"
PROVEDOR_ZDR = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
TRANSITORIOS = {429, 500, 502, 503, 504, 520, 522, 524, 529}
SINAIS_DE_ZDR = ("data policy", "zero data retention")
ANTES_DE_ENVIAR = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
MAIOR_PAUSA = 30


class ErroModelo(Exception):
    pass


class ErroFormato(ErroModelo):
    pass


class ErroEstadoGrande(ErroModelo):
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
    return min(int(pedida), MAIOR_PAUSA) if pedida.isdigit() else 2 * tentativa


def tentar(
    http: httpx.Client, url: str, corpo: dict[str, Any], chave: str, tentativas: int, espera: float
) -> httpx.Response:
    for n in range(1, tentativas + 1):
        try:
            resposta = http.post(
                url, json=corpo, headers={"Authorization": f"Bearer {chave}"}, timeout=espera
            )
        except httpx.TransportError as falha:
            if n == tentativas or not isinstance(falha, ANTES_DE_ENVIAR):
                raise ErroModelo(f"sem resposta do modelo: {type(falha).__name__}") from None
            time.sleep(3 * n)
            continue
        if resposta.status_code not in TRANSITORIOS or n == tentativas:
            return resposta
        time.sleep(pausa(resposta, n))
    raise ErroModelo("nenhuma tentativa foi feita")


def erro_no_corpo(dados: dict[str, Any], status: int) -> ErroModelo:
    erro = dados["error"]
    codigo = erro.get("code") if isinstance(erro, dict) else None
    return falha_do(codigo if isinstance(codigo, int) else status, str(erro)[:2000].lower())


def custo_informado(uso: Mapping[str, Any]) -> float | None:
    custo = uso.get("cost")
    return None if custo is None else float(custo)


def enviar(
    caminho: str,
    corpo: dict[str, Any],
    *,
    chave: str | None,
    cliente: httpx.Client | None = None,
    tentativas: int = 4,
    espera: float = 120,
) -> dict[str, Any]:
    if not chave:
        raise ErroModelo("falta a chave do OpenRouter")
    seguro = {**corpo, "provider": {**corpo.get("provider", {}), **PROVEDOR_ZDR}}
    http = cliente or httpx.Client()
    try:
        resposta = tentar(http, f"{URL_BASE}{caminho}", seguro, chave, tentativas, espera)
    finally:
        if cliente is None:
            http.close()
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
