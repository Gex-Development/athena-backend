import time
from collections.abc import Mapping
from typing import Any

import httpx

URL_BASE = "https://openrouter.ai/api"
PROVEDOR_ZDR = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
TRANSITORIOS = {429, 500, 502, 503, 504, 520, 522, 524, 529}
SINAIS_DE_ZDR = ("zdr", "no endpoints found", "data policy", "data_collection")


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


def conferir(resposta: httpx.Response) -> None:
    status = resposta.status_code
    if status < 400:
        return
    corpo = resposta.text[:2000].lower()
    if status == 402 or (status == 403 and "limit" in corpo):
        raise ErroSemSaldo(f"HTTP {status}: sem saldo ou limite da chave no OpenRouter")
    if any(sinal in corpo for sinal in SINAIS_DE_ZDR):
        raise ErroZDR(f"HTTP {status}: nenhum provedor cumpre ZDR")
    if "max_tokens_exceeded" in corpo:
        raise ErroEstadoGrande(f"HTTP {status}: texto maior que o limite do modelo")
    raise ErroModelo(f"HTTP {status}")


def tentar(
    http: httpx.Client, url: str, corpo: dict[str, Any], chave: str, tentativas: int, espera: float
) -> httpx.Response:
    for n in range(1, tentativas + 1):
        try:
            resposta = http.post(
                url, json=corpo, headers={"Authorization": f"Bearer {chave}"}, timeout=espera
            )
        except httpx.TransportError as falha:
            if n == tentativas:
                raise ErroModelo(f"sem resposta do modelo: {type(falha).__name__}") from None
            time.sleep(3 * n)
            continue
        if resposta.status_code not in TRANSITORIOS or n == tentativas:
            return resposta
        time.sleep(2 * n)
    raise ErroModelo("nenhuma tentativa foi feita")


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
    conferir(resposta)
    try:
        dados = resposta.json()
    except ValueError:
        raise ErroFormato("a resposta do modelo não é JSON") from None
    if not isinstance(dados, dict):
        raise ErroFormato("a resposta do modelo não é um objeto")
    if dados.get("error"):
        raise ErroModelo("o modelo devolveu erro com HTTP 200")
    return dados
