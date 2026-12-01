import base64

import httpx

from athena.planilhas.google import TOKEN

CHAVE_AES = base64.b64encode(b"k" * 32).decode()
CAMPOS = {
    "integrations_key": CHAVE_AES,
    "planilhas_client_id": "cliente-inventado",
    "planilhas_client_secret": "segredo-inventado",
}


def celula(texto="", link=None, **extra):
    return {"formattedValue": texto} | ({"hyperlink": link} if link else {}) | extra


class Google:
    def __init__(self):
        self.pedidos = []
        self.token = (200, {"access_token": "acesso"})
        self.planilhas = {}
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        self.pedidos.append(pedido)
        if str(pedido.url) == TOKEN:
            return httpx.Response(self.token[0], json=self.token[1])
        assert pedido.headers["authorization"] == "Bearer acesso"
        id = pedido.url.path.removeprefix("/v4/spreadsheets/")
        if id not in self.planilhas:
            return httpx.Response(404, json={"error": {"status": "NOT_FOUND"}})
        return httpx.Response(200, json={"properties": {"title": self.planilhas[id]}})
