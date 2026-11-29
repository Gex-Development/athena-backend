from functools import partial

from athena.agentes.etapas import Portas
from athena.ferramentas.contratos import SaidaClassificacao, SaidaConhecimento
from tests.test_regras_fluxo import ACHADO, TEXTO, classe, irritacao


class PortasFalsas:
    def __init__(self, **trocas):
        self.respostas = {
            "classificar": SaidaClassificacao(classificacao=classe(), custo_usd=0.01),
            "buscar_pedido": ACHADO,
            "medir": irritacao(2),
            "conhecimento": SaidaConhecimento(trechos=[]),
            "redigir": TEXTO,
        } | trocas
        self.pedidos = {nome: [] for nome in self.respostas}

    async def responder(self, nome, pedido, medicao=None):
        self.pedidos[nome].append(pedido)
        if medicao:
            medicao.somar_ia(0.01, "typesafe/jev")
        resposta = self.respostas[nome]
        if callable(resposta):
            return await resposta(pedido)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    @property
    def portas(self):
        return Portas(**{nome: partial(self.responder, nome) for nome in self.respostas})
