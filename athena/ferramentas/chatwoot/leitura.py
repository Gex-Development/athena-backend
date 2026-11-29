import httpx

from athena.config.settings import Settings
from athena.ferramentas.chatwoot.modelos import Conversa, ler
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from athena.ferramentas.chatwoot.transporte import Transporte

ROTAS_LEITURA = (Rota("GET", "/conversations/{numero}"), Rota("GET", "/inboxes"))
SEM_ACESSO = ("nao_autorizado", "nao_encontrado")


class ClienteLeitura:
    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.caixas = settings.caixas_de_leitura
        self._transporte = Transporte(settings, ROTAS_LEITURA, http)
        self.conta = self._transporte.conta

    def permitida(self, conversa: Conversa) -> bool:
        return conversa.conta == self.conta and conversa.caixa in self.caixas

    def conversa(self, numero: int, prazo: Prazo) -> Conversa | None:
        if not self.caixas:
            return None
        try:
            dados = self._transporte.pedir("GET", f"/conversations/{numero}", prazo)
        except FalhaChatwoot as falha:
            if falha.codigo not in SEM_ACESSO:
                raise
            dados = None
        if dados is None:
            self._transporte.pedir("GET", "/inboxes", prazo)
            return None
        conversa = ler(Conversa, dados)
        if conversa.numero != numero:
            raise FalhaChatwoot("resposta_invalida")
        return conversa if self.permitida(conversa) else None
