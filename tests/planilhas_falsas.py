import base64

import httpx

from athena.planilhas.google import TOKEN

CHAVE_AES = base64.b64encode(b"k" * 32).decode()
CAMPOS = {
    "integrations_key": CHAVE_AES,
    "planilhas_client_id": "cliente-inventado",
    "planilhas_client_secret": "segredo-inventado",
}


class Google:
    def __init__(self):
        self.pedidos = []
        self.token = (200, {"access_token": "acesso"})
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        self.pedidos.append(pedido)
        assert str(pedido.url) == TOKEN
        return httpx.Response(self.token[0], json=self.token[1])
