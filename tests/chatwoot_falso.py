import json

import httpx

CLIENTE = "ana.inventada@exemplo.com"


def conversa(numero, **campos):
    contato = {"id": 5, "name": "Ana Inventada", "email": CLIENTE, "phone_number": "+5511999998888"}
    return {
        "id": numero,
        "account_id": 1,
        "inbox_id": 62,
        "status": "open",
        "created_at": 1_790_000_000,
        "last_activity_at": 1_790_000_000 + numero,
        "meta": {"channel": "Channel::Api", "sender": contato},
    } | campos


def mensagem(numero, **campos):
    return {
        "id": numero,
        "conversation_id": 702,
        "inbox_id": 62,
        "content": f"texto {numero}",
        "message_type": 0,
        "private": False,
        "created_at": 1_790_000_000 + numero,
        "sender": {"id": 5, "type": "contact"},
    } | campos


def contato(numero, *caixas, **campos):
    return {
        "id": numero,
        "name": "Ana Inventada",
        "email": CLIENTE,
        "phone_number": "+5511999998888",
        "contact_inboxes": [{"inbox": {"id": caixa}} for caixa in caixas or (62,)],
    } | campos


class Chatwoot:
    def __init__(self, conversas):
        self.conversas = {c["id"]: c for c in conversas}
        self.fixas, self.pedidos = {}, []
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def caminhos(self):
        return [p.url.path.removeprefix("/api/v1/accounts/1") for p in self.pedidos]

    def responder(self, pedido):
        self.pedidos.append(pedido)
        caminho = self.caminhos()[-1]
        corpo = json.loads(pedido.content or "null")
        chave = caminho if pedido.method == "GET" else f"{pedido.method} {caminho}"
        return self.fixas.get(chave) or httpx.Response(200, json=self.dados(caminho, corpo))

    def corpos(self):
        posts = [pedido for pedido in self.pedidos if pedido.method == "POST"]
        return [(p.url.path.rsplit("/", 1)[-1], json.loads(p.content)) for p in posts]

    def dados(self, caminho, corpo):
        match caminho.strip("/").split("/"):
            case ["teams"]:
                return [{"id": 3}, {"id": 4}]
            case [_, _, "messages"]:
                return mensagem(1001, **corpo | {"message_type": 1})
            case [_, numero, "assignments"]:
                alvo = self.conversas[int(numero)]
                alvo["meta"] = alvo["meta"] | {"team": {"id": corpo["team_id"]}}
            case [_, numero, *_]:
                self.conversas[int(numero)] |= corpo or {}
        return self.conversas[int(numero)]
