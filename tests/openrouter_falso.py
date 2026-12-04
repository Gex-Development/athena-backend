import json

import httpx

from athena.ferramentas.regras import definir_celula
from tests.jev_falso import CATALOGO, escolha
from tests.test_redator import CERTA


class OpenRouterFalso:
    def __init__(self, motivo="Entrega & Pedido recebido", nivel=1, textos=()):
        submotivos = {m.opcao: m.submotivos for m in CATALOGO.motivos}[motivo]
        celula = definir_celula(CATALOGO.motivo(motivo).codigo).value
        do_time = escolha("backoffice" if celula == "bko" else celula)
        self.respostas = {"C1": escolha(motivo), "CEL": do_time}
        self.submotivo = submotivos[0]
        self.nivel, self.textos = nivel, list(textos)
        self.corpos = []
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        corpo = json.loads(pedido.content)
        assert corpo["provider"]["zdr"] is True
        self.corpos.append((pedido.url.path, corpo))
        if pedido.url.path == "/api/alpha/decisions":
            return httpx.Response(200, json=self.decidir(corpo))
        assert pedido.url.path == "/api/v1/chat/completions"
        return self.escrever()

    def decidir(self, corpo):
        [codigo] = corpo["questions"]
        if codigo == "A4":
            notas = {str(i): 0.95 if i == self.nivel else 0.0125 for i in range(5)}
            resposta = {"type": "score", "probabilities": notas, "confidence": 0.95}
        elif codigo == "A5":
            resposta = {"type": "noul", "noul": 0.02}
        else:
            resposta = self.respostas.get(codigo) or escolha(self.submotivo.opcao)
        return {"answers": {codigo: resposta}, "usage": {"cost": 0.01}}

    def escrever(self):
        texto = self.textos.pop(0) if self.textos else CERTA.conteudo
        if isinstance(texto, int):
            return httpx.Response(texto, json={})
        escolhas = [{"message": {"content": texto}, "finish_reason": "stop"}]
        uso = {"cost": 0.02}
        return httpx.Response(200, json={"choices": escolhas, "model": "autor/m", "usage": uso})

    @property
    def perguntas(self):
        return sorted(c for _, corpo in self.corpos for c in corpo.get("questions", ()))

    @property
    def redacoes(self):
        return [corpo for caminho, corpo in self.corpos if caminho.endswith("completions")]
