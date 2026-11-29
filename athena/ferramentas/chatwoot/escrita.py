from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from athena.config.settings import Settings
from athena.ferramentas.chatwoot import travas
from athena.ferramentas.chatwoot.modelos import DaApi, Id, ler, ler_lista
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from athena.ferramentas.chatwoot.transporte import Transporte
from athena.ferramentas.chatwoot.travas import Alvo, TravaChatwoot
from athena.ferramentas.contratos import Celula

NOTA_PRIVADA = {"message_type": "outgoing", "private": True}
ROTAS_ESCRITA = (
    Rota("GET", "/conversations/{numero}"),
    Rota("GET", "/teams"),
    Rota("POST", "/conversations/{numero}/custom_attributes", frozenset({"custom_attributes"})),
    Rota("POST", "/conversations/{numero}/labels", frozenset({"labels"})),
    Rota("POST", "/conversations/{numero}/assignments", frozenset({"team_id"})),
    Rota("POST", "/conversations/{numero}/messages", frozenset({"content"}), NOTA_PRIVADA),
)


class ComId(DaApi):
    id: Id


class ClienteEscrita:
    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        if not settings.chatwoot_escrita:
            raise TravaChatwoot("escrita_desligada")
        self._caixas = settings.caixas_de_atendimento
        self._times = settings.times_do_chatwoot
        self._transporte = Transporte(settings, ROTAS_ESCRITA, http)

    def time_da(self, celula: Celula) -> int:
        if celula not in self._times:
            raise TravaChatwoot("celula_sem_time")
        return self._times[celula]

    def conferir_time(self, time: int, prazo: Prazo) -> None:
        lista = {"payload": self._transporte.pedir("GET", "/teams", prazo)}
        if time not in {achado.id for achado in ler_lista(ComId, lista)}:
            raise TravaChatwoot("celula_sem_time")

    def abrir(self, conversa: int, prazo: Prazo) -> Alvo:
        if type(conversa) is not int:
            raise FalhaChatwoot("rota_recusada")
        if not self._caixas:
            raise TravaChatwoot("caixa_fora_da_lista")
        alvo = ler(Alvo, self._transporte.pedir("GET", f"/conversations/{conversa}", prazo))
        if alvo.conversa != conversa:
            raise FalhaChatwoot("resposta_invalida")
        travas.conferir_alvo(alvo, self._transporte.conta, self._caixas)
        return alvo

    def _postar(self, alvo: Alvo, recurso: str, corpo: Mapping[str, object], prazo: Prazo) -> Any:
        travas.conferir_alvo(alvo, self._transporte.conta, self._caixas)
        caminho = f"/conversations/{alvo.conversa}/{recurso}"
        return self._transporte.pedir("POST", caminho, prazo, corpo=corpo)

    def gravar_atributos(self, alvo: Alvo, novos: Mapping[str, object], prazo: Prazo) -> None:
        travas.conferir_atributos(novos)
        corpo = {"custom_attributes": {**alvo.atributos, **novos}}
        self._postar(alvo, "custom_attributes", corpo, prazo)
        gravados = self.abrir(alvo.conversa, prazo).atributos
        if any(gravados.get(chave) != valor for chave, valor in novos.items()):
            raise FalhaChatwoot("resposta_invalida")

    def acrescentar_etiquetas(self, alvo: Alvo, novas: Sequence[str], prazo: Prazo) -> None:
        travas.conferir_etiquetas(novas)
        todas = list(dict.fromkeys([*alvo.etiquetas, *novas]))
        self._postar(alvo, "labels", {"labels": todas}, prazo)
        if not set(todas) <= set(self.abrir(alvo.conversa, prazo).etiquetas):
            raise FalhaChatwoot("resposta_invalida")

    def definir_time(self, alvo: Alvo, time: int, prazo: Prazo) -> None:
        if type(time) is not int or time not in self._times.values():
            raise TravaChatwoot("celula_sem_time")
        self._postar(alvo, "assignments", {"team_id": time}, prazo)
        if self.abrir(alvo.conversa, prazo).time != time:
            raise FalhaChatwoot("resposta_invalida")

    def nota_privada(self, alvo: Alvo, texto: str, prazo: Prazo) -> int:
        travas.conferir_nota(texto)
        corpo = {"content": texto, **NOTA_PRIVADA}
        resposta = self._postar(alvo, "messages", corpo, prazo)
        if not isinstance(resposta, dict) or resposta.get("private") is not True:
            raise TravaChatwoot("mensagem_publica")
        return ler(ComId, resposta).id
