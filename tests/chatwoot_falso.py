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
        self.fixas, self.mensagens, self.pedidos, self.contatos = {}, {}, [], []
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def caminhos(self):
        return [p.url.path.removeprefix("/api/v1/accounts/1") for p in self.pedidos]

    def responder(self, pedido):
        self.pedidos.append(pedido)
        caminho = self.caminhos()[-1]
        chave = caminho if pedido.method == "GET" else f"{pedido.method} {caminho}"
        if chave in self.fixas:
            return self.fixas[chave]
        if pedido.method == "POST":
            return httpx.Response(200, json=self.escrever(caminho, json.loads(pedido.content)))
        return httpx.Response(200, json=self.dados(caminho, pedido.url.params))

    def corpos(self):
        posts = [pedido for pedido in self.pedidos if pedido.method == "POST"]
        return [(p.url.path.rsplit("/", 1)[-1], json.loads(p.content)) for p in posts]

    def escrever(self, caminho, corpo):
        _, numero, recurso = caminho.strip("/").split("/")
        alvo = self.conversas[int(numero)]
        if recurso == "messages":
            lista = self.mensagens.setdefault(int(numero), [])
            fixos = {"message_type": 1, "conversation_id": int(numero)}
            lista.append(mensagem(len(lista) + 1001, **corpo | fixos))
            return lista[-1]
        if recurso == "assignments":
            alvo["meta"] = alvo["meta"] | {"team": {"id": corpo["team_id"]}}
        else:
            alvo |= corpo
        return alvo

    def dados(self, caminho, params):
        match caminho.strip("/").split("/"):
            case ["teams"]:
                return [{"id": 3}, {"id": 4}]
            case ["inboxes"]:
                return {"payload": [{"id": 62, "name": "Caixa de Teste"}]}
            case ["contacts", "search"]:
                termo, inicio = params["q"].lower(), 15 * (int(params["page"]) - 1)
                achados = [c for c in self.contatos if termo in str(c).lower()]
                return {"payload": achados[inicio : inicio + 15]}
            case ["contacts", numero, "conversations"]:
                todas = self.conversas.values()
                return {"payload": [c for c in todas if c["meta"]["sender"]["id"] == int(numero)]}
            case [_, numero, "messages"]:
                antes = int(params.get("before", 10**9))
                todas = [m for m in self.mensagens.get(int(numero), []) if m["id"] < antes]
                return {"payload": todas[-20:]}
        return self.conversas[int(caminho.rsplit("/", 1)[-1])]
