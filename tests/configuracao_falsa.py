import json
from contextlib import nullcontext
from types import SimpleNamespace

from athena.config import painel
from athena.conhecimento import regras


class EngineFalsa:
    def __init__(self):
        self.valores = {}
        self.regras = []

    def connect(self):
        return nullcontext(self)

    begin = connect

    def execute(self, consulta, parametros=None):
        if consulta is regras.LER:
            return self.regras
        if parametros is None:
            return None
        chave = parametros["chave"]
        if consulta is painel.GRAVAR:
            self.valores[chave] = json.loads(parametros["valor"])
            return None
        assert consulta is painel.LER
        linha = SimpleNamespace(valor=self.valores[chave]) if chave in self.valores else None
        return SimpleNamespace(first=lambda: linha)
