from functools import partial

from athena.agentes.etapas import Portas
from athena.ferramentas.contratos import SaidaClassificacao, SaidaConhecimento, SaidaGravacao
from tests.test_regras_fluxo import ACHADO, TEXTO, classe, irritacao


class PortasFalsas:
    def __init__(self, **trocas):
        self.respostas = {
            "classificar": SaidaClassificacao(classificacao=classe(), custo_usd=0.01),
            "buscar_pedido": ACHADO,
            "medir": irritacao(2, celula="retencao"),
            "irritacoes": (),
            "conhecimento": SaidaConhecimento(trechos=[]),
            "redigir": TEXTO,
            "gravar": SaidaGravacao(gravados=["nota_privada"]),
            "lidos": {},
            "teto_estourou": False,
            "em_rajada": False,
            "original": None,
        } | trocas
        self.pedidos = {nome: [] for nome in self.respostas}

    async def responder(self, nome, pedido, medicao=None):
        self.pedidos[nome].append(pedido)
        if medicao:
            medicao.somar_ia(0.01, "typesafe/jev")
        resposta = self.respostas[nome]
        if isinstance(resposta, list):
            resposta = resposta.pop(0)
        if callable(resposta):
            return await resposta(pedido)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    @property
    def portas(self):
        return Portas(**{nome: partial(self.responder, nome) for nome in self.respostas})

    @property
    def notas(self):
        return [gravacao.nota_privada for gravacao in self.pedidos["gravar"]]
