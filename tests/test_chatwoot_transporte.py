import gzip
import logging
import traceback
from unittest.mock import Mock

import httpx
import pytest

from athena.config.settings import Settings
from athena.ferramentas.chatwoot import transporte as modulo
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from athena.ferramentas.chatwoot.transporte import Transporte, http_do_processo

TOKEN, CLIENTE = "token-inventado", "ana.inventada@exemplo.com"
URL, CONTA, CAMINHO = "https://chat.exemplo.com", "/api/v1/accounts/1", "/conversations/7/labels"
ESCRITA = {"metodo": "POST", "caminho": CAMINHO, "params": None}
LEITURA = (Rota("GET", "/contacts/search"), Rota("GET", "/profile", na_conta=False))
ROTAS = (*LEITURA, Rota("POST", "/conversations/{numero}/labels", frozenset({"labels"})))
INVALIDOS = (CLIENTE, "", "[NaN]", "[1e999]", '"x"', "[" * 200_000, f"[{' ' * 5_000_000}]")
ESPERAS = [("1", 9, [1]), ("2", 9, [2]), ("3", 9, []), ("Fri, 01", 9, []), ("2", 1, [])]
RESTOS = ("u:s@x", "x?a=1", "x..y", "x:0", "x:65536", "x:99999", "300.1.1.1", "010.0.0.1")
RUINS = (None, "chat.com", *(f"https://{resto}" for resto in RESTOS))
ERRADAS = {"api_url": RUINS, "conta": (None, 0, -1), "api_token": (None, " ", "a\nb", "é")}
QUEDAS = (429, 502, 503, 504, httpx.ConnectError, httpx.RemoteProtocolError)
RECUSAS = {401: "nao_autorizado", 408: "tempo", 500: "indisponivel", 501: "indisponivel"}
DESTINOS = (f"mailto:{CLIENTE}", "https://x:abc", f"https://x/{CLIENTE}")
DESVIOS = [httpx.Response(302, headers={"location": destino}) for destino in DESTINOS]
COMPACTADA = {"content": gzip.compress(b"[]"), "headers": {"content-encoding": "gzip"}}
FALHAS = [
    (httpx.ReadTimeout(CLIENTE), "tempo", 1),
    (httpx.WriteError(CLIENTE), "indisponivel", 2),
    *((desvio, "resposta_invalida (HTTP 302)", 1) for desvio in DESVIOS),
    *((httpx.Response(n, text=CLIENTE), f"{c} (HTTP {n})", 1) for n, c in RECUSAS.items()),
    *((httpx.Response(200, text=texto), "resposta_invalida", 1) for texto in INVALIDOS),
    (httpx.Response(200, **COMPACTADA), "resposta_invalida", 1),
]
INVIAVEIS = [
    {"metodo": "DELETE"},
    *({"params": {"q": texto}} for texto in ("\ud83d", "x" * 70_000)),
    *(ESCRITA | {"corpo": {"labels": valor}} for valor in ("\ud83d", float("nan"), {1})),
    ESCRITA | {"corpo": {"labels": []}, "params": {"status": "resolved"}},
]
CERTA = httpx.Response(200, json=[], headers={"set-cookie": "sessao=1"})


def servir(*respostas):
    servidor = Mock(side_effect=[*respostas, *[respostas[-1]] * 3])
    servidor.http = httpx.Client(transport=httpx.MockTransport(servidor))
    return servidor


@pytest.fixture(autouse=True)
def esperas(monkeypatch):
    feitas = []
    monkeypatch.setattr(modulo.time, "sleep", feitas.append)
    return feitas


def montar(http=None, **valores):
    base = {"chatwoot_api_url": f"{URL}/", "chatwoot_conta": 1, "chatwoot_api_token": TOKEN}
    settings = Settings(database_url="postgresql://u:s@h/db", **base)
    return Transporte(settings.model_copy(update=valores), ROTAS, http)


def buscar(servidor, prazo=None, metodo="GET", caminho="/contacts/search", **opcoes):
    opcoes = {"params": {"q": CLIENTE}} | opcoes
    return montar(servidor.http).pedir(metodo, caminho, prazo or Prazo(), **opcoes)


def falha_de(*respostas, **opcoes):
    servidor = servir(*respostas)
    with pytest.raises(FalhaChatwoot) as erro:
        buscar(servidor, **opcoes)
    return erro.value, [chamada.args[0] for chamada in servidor.call_args_list]


def test_pede_na_conta_ou_no_perfil_com_o_token_e_sem_guardar_cookie(caplog):
    caplog.set_level(logging.INFO)
    servidor = servir(CERTA)
    assert buscar(servidor) == buscar(servidor, caminho="/profile") == []
    assert buscar(servidor, **ESCRITA, corpo={"labels": ["x"]}) == []
    busca, perfil, escrita = pedidos = [chamada.args[0] for chamada in servidor.call_args_list]
    assert str(busca.url.copy_with(query=None)) == f"{URL}{CONTA}/contacts/search"
    assert (busca.url.params["q"], perfil.url.path) == (CLIENTE, "/api/v1/profile")
    assert (escrita.url.path, escrita.content) == (f"{CONTA}{CAMINHO}", b'{"labels":["x"]}')
    nomes = ("api_access_token", "accept-encoding", "cookie")
    vistos = {tuple(map(pedido.headers.get, nomes)) for pedido in pedidos}
    assert (vistos, "GET /profile ok " in caplog.text) == ({(TOKEN, "identity", None)}, True)


def test_pedido_seguinte_nao_leva_o_cookie_guardado_pelo_cliente():
    servidor = servir(CERTA)
    buscar(servidor)
    assert servidor.http.cookies.get("sessao") == "1"
    buscar(servidor)
    assert "cookie" not in servidor.call_args.args[0].headers


@pytest.mark.parametrize("opcoes", INVIAVEIS)
def test_pedido_invalido_nao_sai(opcoes):
    falha, pedidos = falha_de(CERTA, **opcoes)
    assert (falha.codigo, falha.__context__, pedidos) == ("rota_recusada", None, [])


@pytest.mark.parametrize("queda", QUEDAS)
def test_so_a_leitura_repete_e_uma_vez(queda, esperas):
    passageira = httpx.Response(queda) if isinstance(queda, int) else queda("x")
    assert (buscar(servir(passageira, CERTA)), esperas) == ([], [0.5])
    assert len(falha_de(passageira)[1]) == 2
    assert len(falha_de(passageira, **ESCRITA, corpo={"labels": []})[1]) == 1


@pytest.mark.parametrize(("pedida", "prazo", "feitas"), ESPERAS)
def test_espera_respeita_o_servidor_e_o_prazo(pedida, prazo, feitas, esperas):
    ocupado = httpx.Response(429, headers={"retry-after": pedida}, text=" " * 5_000_001)
    falha, pedidos = falha_de(ocupado, prazo=Prazo(prazo))
    assert (falha.status, esperas, len(pedidos)) == (429, feitas, len(feitas) + 1)


def test_prazo_vale_antes_do_pedido_e_no_meio_da_resposta():
    lenta = httpx.Response(200, content=iter([b"[]"]))
    for restos in ([0], [1, 0]):
        falha, pedidos = falha_de(lenta, prazo=Mock(**{"restante.side_effect": restos}))
        assert (falha.codigo, len(pedidos)) == ("tempo", len(restos) - 1)
    assert (lenta.is_closed, set(pedidos[0].extensions["timeout"].values())) == (True, {1})


@pytest.mark.parametrize(("partes", "chega"), [([b"[]"], True), ([b"[", b"]"], False)])
def test_resposta_de_escrita_que_chegou_inteira_vale_mesmo_sem_prazo(partes, chega):
    resposta = httpx.Response(200, content=iter(partes))
    opcoes = ESCRITA | {"corpo": {"labels": []}, "prazo": Mock(**{"restante.side_effect": [1, 0]})}
    if chega:
        assert buscar(servir(resposta), **opcoes) == []
    else:
        assert falha_de(resposta, **opcoes)[0].codigo == "tempo"
    assert resposta.is_closed


@pytest.mark.parametrize(("resposta", "falha_esperada", "envios"), FALHAS)
def test_falha_vira_codigo_sem_dado_em_erro_nem_em_log(resposta, falha_esperada, envios, caplog):
    with caplog.at_level(logging.DEBUG):
        falha, pedidos = falha_de(resposta)
    saida = "".join(traceback.format_exception(falha)) + caplog.text
    assert (str(falha), len(pedidos)) == (f"Chatwoot: {falha_esperada}", envios)
    assert (f"GET /contacts/search {falha} " in caplog.text, falha.__context__) == (True, None)
    assert not [dado for dado in ("ana.inventada", TOKEN) if dado in saida]


@pytest.mark.parametrize("campo", ERRADAS)
def test_configuracao_invalida_nao_monta(campo, caplog):
    for valor in ERRADAS[campo]:
        with pytest.raises(FalhaChatwoot, match="sem_configuracao"):
            montar(**{f"chatwoot_{campo}": valor})
    nomes = [registro.getMessage().split(": ")[-1] for registro in caplog.records]
    assert nomes == [f"ATHENA_CHATWOOT_{campo.upper()}"] * len(ERRADAS[campo])


def test_so_o_ambiente_local_aceita_http():
    montar(chatwoot_api_url="http://chat.exemplo.com")
    montar(chatwoot_api_url="HTTPS://chat.exemplo.com:65535/raiz", ambiente="producao")
    with pytest.raises(FalhaChatwoot, match="sem_configuracao"):
        montar(chatwoot_api_url="http://chat.exemplo.com", ambiente="producao")
    assert (http_do_processo() is http_do_processo(), http_do_processo().trust_env) == (True, False)
