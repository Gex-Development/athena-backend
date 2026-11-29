import json

import httpx

from athena.sensor.catalogo import carregar
from athena.sensor.consulta import Sensor

CATALOGO = carregar()


def escolha(opcao, confianca=0.95):
    return {"type": "choice", "choice": opcao, "confidence": confianca}


class JevFalso:
    def __init__(self, *respostas, custo=0.01):
        self.respostas = list(respostas)
        self.uso = {} if custo is None else {"cost": custo}
        self.pedidos, self.esperas, self.perguntas = [], [], []

    def responder(self, pedido):
        corpo = json.loads(pedido.content)
        self.pedidos.append(corpo)
        self.perguntas += corpo["questions"]
        self.esperas.append(pedido.extensions["timeout"]["read"])
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        if isinstance(resposta, httpx.Response):
            return resposta
        [codigo] = corpo["questions"]
        return httpx.Response(200, json={"answers": {codigo: resposta}, "usage": self.uso})

    def sensor(self, cortes=None):
        cliente = httpx.Client(transport=httpx.MockTransport(self.responder))
        return Sensor(CATALOGO, lambda: cortes or {}, "chave", cliente)


class JevLento(JevFalso):
    agora = 0.0

    def __init__(self, *passos):
        super().__init__(*[resposta for _, resposta in passos])
        self.demoras = [demora for demora, _ in passos]

    def monotonic(self):
        return self.agora

    def passar(self, segundos):
        self.agora += segundos

    def responder(self, pedido):
        resposta, demora, limite = super().responder(pedido), self.demoras.pop(0), self.esperas[-1]
        self.passar(min(demora, limite))
        if demora > limite:
            raise httpx.ReadTimeout("x")
        return resposta
