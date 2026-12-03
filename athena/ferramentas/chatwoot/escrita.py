import hashlib
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

import httpx

from athena.config.settings import Settings
from athena.ferramentas.chatwoot import travas
from athena.ferramentas.chatwoot.modelos import DaApi, Id, Mensagem, ler, ler_lista
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from athena.ferramentas.chatwoot.transporte import Transporte
from athena.ferramentas.chatwoot.travas import Alvo, TravaChatwoot
from athena.ferramentas.contratos import Celula

NOTA_PRIVADA = {"message_type": "outgoing", "private": True}
MENSAGEM_DE_SAIDA = 1
MAX_PAGINAS = 10
PRAZO_DA_BUSCA = 10.0
RECUSAS = ("nao_autorizado", "nao_encontrado", "resposta_invalida")
SEM_RELEITURA = (FalhaChatwoot, TravaChatwoot)
ROTAS_ESCRITA = (
    Rota("GET", "/conversations/{numero}"),
    Rota("GET", "/conversations/{numero}/messages"),
    Rota("GET", "/teams"),
    Rota("POST", "/conversations/{numero}/custom_attributes", frozenset({"custom_attributes"})),
    Rota("POST", "/conversations/{numero}/labels", frozenset({"labels"})),
    Rota("POST", "/conversations/{numero}/assignments", frozenset({"team_id"})),
    Rota("POST", "/conversations/{numero}/messages", frozenset({"content"}), NOTA_PRIVADA),
)
RESOLVIDA = {"status": "resolved"}
ROTA_DE_RESOLVER = Rota("POST", "/conversations/{numero}/toggle_status", fixos=RESOLVIDA)


def _nada() -> None:
    pass


class NotaIncerta(Exception):
    def __init__(self) -> None:
        super().__init__("não dá para saber se a nota desta mensagem já saiu")


class EscritaRecusada(FalhaChatwoot):
    pass


class ComId(DaApi):
    id: Id


def resumo_da_nota(texto: str) -> str:
    return hashlib.sha256(texto.strip().encode(errors="surrogatepass")).hexdigest()


def diferentes(lidos: Mapping[str, object], novos: Mapping[str, object]) -> dict[str, object]:
    return {
        k: v
        for k, v in novos.items()
        if lidos.get(k) != v or isinstance(lidos.get(k), bool) != isinstance(v, bool)
    }


class ClienteEscrita:
    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        if not settings.chatwoot_escrita:
            raise TravaChatwoot("escrita_desligada")
        self._caixas = settings.caixas_de_atendimento
        self._times = settings.times_do_chatwoot
        self._etiquetas_48h = settings.etiquetas_48h
        self.resolve = settings.chatwoot_resolver_duplicado
        rotas = (*ROTAS_ESCRITA, ROTA_DE_RESOLVER) if self.resolve else ROTAS_ESCRITA
        self._transporte = Transporte(settings, rotas, http)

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
        travas.conferir_alvo(alvo, self._transporte.conta, self._caixas, self._etiquetas_48h)
        return alvo

    def _postar(self, alvo: Alvo, recurso: str, corpo: Mapping[str, object], prazo: Prazo) -> Any:
        travas.conferir_alvo(alvo, self._transporte.conta, self._caixas, self._etiquetas_48h)
        caminho = f"/conversations/{alvo.conversa}/{recurso}"
        return self._transporte.pedir("POST", caminho, prazo, corpo=corpo)

    def _postar_o_que_pode_faltar(
        self, alvo: Alvo, recurso: str, corpo: Mapping[str, object], prazo: Prazo
    ) -> None:
        try:
            self._postar(alvo, recurso, corpo, prazo)
        except FalhaChatwoot as falha:
            if falha.status is None or falha.codigo not in RECUSAS:
                raise
            raise EscritaRecusada(falha.codigo, falha.status) from None

    def gravar_atributos(
        self,
        alvo: Alvo,
        novos: Mapping[str, object],
        prazo: Prazo,
        ao_confirmar: Callable[[], object] = _nada,
    ) -> None:
        travas.conferir_atributos(novos)
        corpo = {"custom_attributes": {**alvo.atributos, **novos}}
        self._postar(alvo, "custom_attributes", corpo, prazo)
        ao_confirmar()
        if diferentes(self.abrir(alvo.conversa, prazo).atributos, novos):
            raise FalhaChatwoot("resposta_invalida")

    def acrescentar_etiquetas(
        self,
        alvo: Alvo,
        novas: Sequence[str],
        prazo: Prazo,
        ao_confirmar: Callable[[], object] = _nada,
    ) -> None:
        travas.conferir_etiquetas(novas)
        todas = list(dict.fromkeys([*alvo.etiquetas, *novas]))
        self._postar_o_que_pode_faltar(alvo, "labels", {"labels": todas}, prazo)
        try:
            lidas = self.abrir(alvo.conversa, prazo).etiquetas
        except SEM_RELEITURA:
            ao_confirmar()
            raise
        if not set(todas) <= set(lidas):
            raise EscritaRecusada("resposta_invalida")
        ao_confirmar()

    def definir_time(
        self, alvo: Alvo, time: int, prazo: Prazo, ao_confirmar: Callable[[], object] = _nada
    ) -> None:
        if type(time) is not int or time not in self._times.values():
            raise TravaChatwoot("celula_sem_time")
        self._postar_o_que_pode_faltar(alvo, "assignments", {"team_id": time}, prazo)
        ao_confirmar()
        if self.abrir(alvo.conversa, prazo).time != time:
            raise EscritaRecusada("resposta_invalida")

    def resolver(self, alvo: Alvo, prazo: Prazo) -> None:
        self._postar(alvo, "toggle_status", dict(RESOLVIDA), prazo)

    def nota_privada(
        self, alvo: Alvo, texto: str, prazo: Prazo, do_caso: Sequence[str] = ()
    ) -> int:
        travas.conferir_nota(texto, do_caso)
        corpo = {"content": texto, **NOTA_PRIVADA}
        resposta = self._postar(alvo, "messages", corpo, prazo)
        if not isinstance(resposta, dict) or resposta.get("private") is not True:
            raise TravaChatwoot("mensagem_publica")
        return ler(ComId, resposta).id

    def _saidas(self, alvo: Alvo, mensagem: int, prazo: Prazo) -> list[Mensagem]:
        caminho = f"/conversations/{alvo.conversa}/messages"
        saidas: list[Mensagem] = []
        antes = None
        for _ in range(MAX_PAGINAS):
            params = {"before": antes} if antes else None
            dados = self._transporte.pedir("GET", caminho, prazo, params=params)
            pagina = ler_lista(Mensagem, dados)
            repetida = antes is not None and any(lida.id >= antes for lida in pagina)
            if repetida or any(lida.conversa != alvo.conversa for lida in pagina):
                raise FalhaChatwoot("resposta_invalida")
            saidas += [m for m in pagina if m.tipo == MENSAGEM_DE_SAIDA and m.id > mensagem]
            antes = min((lida.id for lida in pagina), default=0)
            if antes <= mensagem:
                return saidas
        raise NotaIncerta

    def achar_nota(
        self, alvo: Alvo, resumo: str, mensagem: int, outras: Collection[int | None], prazo: Prazo
    ) -> int | None:
        travas.conferir_alvo(alvo, self._transporte.conta, self._caixas, self._etiquetas_48h)
        busca = Prazo(min(PRAZO_DA_BUSCA, prazo.restante()))
        try:
            saidas = self._saidas(alvo, mensagem, busca)
        except FalhaChatwoot:
            if busca.restante() > 0:
                raise
            raise NotaIncerta from None
        iguais = [m for m in saidas if resumo_da_nota(m.texto or "") == resumo]
        livres = {m.id for m in iguais if m.privada} - {*outras}
        if not livres and not all(m.privada for m in iguais):
            raise TravaChatwoot("mensagem_publica")
        return min(livres, default=None)
