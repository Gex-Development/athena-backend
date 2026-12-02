import base64
import json
import re

import httpx

from athena.config.cifra import cifrar
from athena.config.settings import Settings
from athena.ferramentas.planilhas.acervo import Acervo
from athena.ferramentas.registro import rodar
from athena.planilhas.acesso import CHAVE, CHAVE_DA_SELECAO
from athena.planilhas.google import TOKEN
from tests.configuracao_falsa import EngineFalsa

CHAVE_AES = base64.b64encode(b"k" * 32).decode()
CAMPOS = {
    "integrations_key": CHAVE_AES,
    "planilhas_client_id": "cliente-inventado",
    "planilhas_client_secret": "segredo-inventado",
}
FAIXA = re.compile(r"'(.+)'!A(\d+):[A-Z]+(\d+)")


def celula(texto="", link=None, **extra):
    return {"formattedValue": texto} | ({"hyperlink": link} if link else {}) | extra


class AbaFalsa:
    def __init__(self, titulo, *linhas, total=1000, colunas=26, tipo="GRID"):
        self.titulo, self.linhas, self.total = titulo, linhas, total
        self.colunas, self.tipo = colunas, tipo

    def bloco(self, de, ate):
        linhas = self.linhas[de - 1 : ate]
        valores = [[celula(v) if isinstance(v, str) else v for v in linha] for linha in linhas]
        bloco = {"rowData": [{"values": v} if v else {} for v in valores]}
        return bloco | ({"startRow": de - 1} if de > 1 else {})

    def folha(self, numero):
        grade = {"rowCount": self.total, "columnCount": self.colunas}
        campos = {"sheetId": numero, "title": self.titulo, "index": numero, "gridProperties": grade}
        return {"properties": campos | {"sheetType": self.tipo}}


class Google:
    def __init__(self):
        self.pedidos, self.faixas = [], []
        self.token = (200, {"access_token": "acesso"})
        self.planilhas, self.abas, self.arquivos = {}, {}, {}
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        self.pedidos.append(pedido)
        if str(pedido.url) == TOKEN:
            return httpx.Response(self.token[0], json=self.token[1])
        assert pedido.headers["authorization"] == "Bearer acesso"
        if pedido.url.host == "www.googleapis.com":
            return self.drive(pedido)
        id = pedido.url.path.removeprefix("/v4/spreadsheets/")
        if id not in self.planilhas:
            return httpx.Response(404, json={"error": {"status": "NOT_FOUND"}})
        abas, faixas = self.abas.get(id, []), pedido.url.params.get_list("ranges")
        if faixas:
            self.faixas.append(faixas)
            return httpx.Response(200, json=self.grade(abas, faixas))
        folhas = [aba.folha(numero) for numero, aba in enumerate(abas)][::-1]
        corpo = {"properties": {"title": self.planilhas[id]}, "sheets": folhas}
        return httpx.Response(200, json=corpo)

    def drive(self, pedido):
        arquivo = self.arquivos.get(pedido.url.path.removeprefix("/drive/v3/files/"))
        if arquivo is None:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        nome, corpo = arquivo
        if "fields" in pedido.url.params:
            return httpx.Response(200, json={"name": nome, "mimeType": "application/pdf"})
        return httpx.Response(200, content=corpo)

    def grade(self, abas, faixas):
        blocos = {}
        for faixa in faixas:
            titulo, de, ate = FAIXA.fullmatch(faixa).groups()
            numero = [aba.titulo for aba in abas].index(titulo.replace("''", "'"))
            blocos.setdefault(numero, []).append(abas[numero].bloco(int(de), int(ate)))
        return {"sheets": [{"properties": {"sheetId": n}, "data": d} for n, d in blocos.items()]}


class Planilhas:
    def __init__(self, criar):
        self.google, self.engine = Google(), EngineFalsa()
        settings = Settings(database_url="postgresql://u:s@h/db", **CAMPOS)
        self.engine.valores[CHAVE] = cifrar(CHAVE_AES, CHAVE, "renova").model_dump()
        self.engine.valores[CHAVE_DA_SELECAO] = {"planilhas": {}}
        self.acervo = Acervo(settings, self.engine, self.google.http)
        self.ferramenta = criar(self.acervo)

    def ligar(self, id, titulo, *abas):
        self.google.planilhas[id], self.google.abas[id] = titulo, abas
        self.engine.valores[CHAVE_DA_SELECAO]["planilhas"][id] = titulo

    def usar(self, **argumentos):
        return json.loads(rodar(self.ferramenta, argumentos))
