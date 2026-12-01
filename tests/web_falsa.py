import httpx

IP_PUBLICO = "93.184.216.34"


async def fluxo(pedacos):
    for pedaco in pedacos:
        yield pedaco


class WebFalsa:
    def __init__(self):
        self.dns = {}
        self.sites = {}
        self.pedidos = []
        self.transporte = httpx.MockTransport(self.responder)

    def pagina(self, url, *pedacos, status=200, ips=(IP_PUBLICO,), cabecalhos=None):
        self.dns.setdefault(httpx.URL(url).host, list(ips))
        cabecalhos = {"content-type": "text/html", **(cabecalhos or {})}
        self.sites[url] = httpx.Response(status, headers=cabecalhos, content=fluxo(pedacos))

    async def resolver(self, host):
        if host not in self.dns:
            raise OSError("sem DNS")
        return self.dns[host]

    async def responder(self, pedido):
        self.pedidos.append(pedido)
        resposta = self.sites[str(pedido.url.copy_with(host=pedido.headers["host"]))]
        return await resposta() if callable(resposta) else resposta
