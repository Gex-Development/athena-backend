import httpx

IP_PUBLICO = "93.184.216.34"


async def fluxo(pedacos, lidos):
    for pedaco in pedacos:
        lidos.append(pedaco)
        yield pedaco


class TransporteDeQuemChama(httpx.MockTransport):
    fechado = False

    async def handle_async_request(self, request):
        assert not self.fechado
        return await super().handle_async_request(request)

    async def aclose(self):
        self.fechado = True


class WebFalsa:
    def __init__(self):
        self.dns = {}
        self.sites = {}
        self.lidos = {}
        self.pedidos = []
        self.transporte = TransporteDeQuemChama(self.responder)

    def pagina(self, url, *pedacos, status=200, ips=(IP_PUBLICO,), cabecalhos=None):
        self.dns.setdefault(httpx.URL(url).host, list(ips))
        cabecalhos = {"content-type": "text/html", **(cabecalhos or {})}
        self.lidos[url] = []
        self.sites[url] = httpx.Response(
            status, headers=cabecalhos, content=fluxo(pedacos, self.lidos[url])
        )

    async def resolver(self, host):
        if host not in self.dns:
            raise OSError("sem DNS")
        return self.dns[host]

    async def responder(self, pedido):
        self.pedidos.append(pedido)
        resposta = self.sites[str(pedido.url.copy_with(host=pedido.headers["host"]))]
        return await resposta() if callable(resposta) else resposta
