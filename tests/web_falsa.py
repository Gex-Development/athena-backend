import httpx

IP_PUBLICO = "93.184.216.34"


class WebFalsa:
    def __init__(self):
        self.dns = {}
        self.sites = {}
        self.pedidos = []
        self.lidos = 0
        self.transporte = httpx.MockTransport(self.responder)

    async def fluxo(self, pedacos):
        for pedaco in pedacos:
            self.lidos += 1
            yield await pedaco() if callable(pedaco) else pedaco

    def pagina(self, url, *pedacos, status=200, ips=(IP_PUBLICO,), cabecalhos=None):
        self.dns.setdefault(httpx.URL(url).host, list(ips))
        self.sites[url] = httpx.Response(status, headers=cabecalhos, content=self.fluxo(pedacos))
        self.sites[url].headers.setdefault("content-type", "text/html")

    def redireciona(self, url, *destinos, status=302):
        cabecalhos = [("location", destino) for destino in destinos]
        self.pagina(url, b"segredo", status=status, cabecalhos=cabecalhos)

    async def resolver(self, host):
        if host not in self.dns:
            raise OSError("sem DNS")
        return self.dns[host]

    async def responder(self, pedido):
        self.pedidos.append(pedido)
        resposta = self.sites[str(pedido.url.copy_with(host=pedido.headers["host"]))]
        return await resposta() if callable(resposta) else resposta
