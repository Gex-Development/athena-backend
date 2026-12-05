import time
from contextlib import suppress
from dataclasses import dataclass

import httpx

from athena.config.settings import Settings
from athena.ferramentas.chatwoot.modelos import (
    Caixa,
    ContatoDaBusca,
    Conversa,
    Mensagem,
    itens_de,
    ler,
    ler_lista,
)
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo, Rota
from athena.ferramentas.chatwoot.transporte import Transporte

ROTAS_LEITURA = (
    Rota("GET", "/conversations/{numero}"),
    Rota("GET", "/conversations/{numero}/messages"),
    Rota("GET", "/contacts/search"),
    Rota("GET", "/contacts/{id}/conversations"),
    Rota("GET", "/inboxes"),
)
SEM_ACESSO = ("nao_autorizado", "nao_encontrado")
MENSAGENS_POR_PAGINA = 20
CONTATOS_POR_PAGINA = 15
OPCOES_DA_BUSCA = {"sort": "-last_activity_at", "include_contact_inboxes": "true"}
CONVERSAS_POR_CONTATO = 20
VALIDADE_DOS_NOMES = 600
ESPERA_APOS_FALHA = 30


@dataclass(frozen=True)
class Pagina[T]:
    itens: tuple[T, ...]
    completa: bool


def _positivo(nome: str, valor: int) -> None:
    if type(valor) is not int or valor < 1:
        raise ValueError(f"{nome} precisa ser um inteiro maior que zero")


class ClienteLeitura:
    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.caixas = settings.caixas_de_leitura
        self._transporte = Transporte(settings, ROTAS_LEITURA, http)
        self.conta = self._transporte.conta
        self._nomes: dict[int, str] = {}
        self._nomes_valem_ate = 0.0

    def permitida(self, conversa: Conversa) -> bool:
        return conversa.conta == self.conta and conversa.caixa in self.caixas

    def conversa(self, numero: int, prazo: Prazo) -> Conversa | None:
        if not self.caixas:
            return None
        if type(numero) is not int:
            raise FalhaChatwoot("rota_recusada")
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

    def mensagens(self, conversa: Conversa, limite: int, prazo: Prazo) -> Pagina[Mensagem]:
        _positivo("limite", limite)
        if not self.permitida(conversa):
            raise FalhaChatwoot("rota_recusada")
        caminho = f"/conversations/{conversa.numero}/messages"
        vistas: dict[int, Mensagem] = {}
        da_caixa: list[Mensagem] = []
        acabou = False
        while len(da_caixa) < limite and not acabou:
            antes = min(vistas, default=None)
            params = {"before": antes} if antes else None
            dados = self._transporte.pedir("GET", caminho, prazo, params=params)
            pagina = ler_lista(Mensagem, dados)
            if any(mensagem.conversa != conversa.numero for mensagem in pagina):
                raise FalhaChatwoot("resposta_invalida")
            vistas |= {mensagem.id: mensagem for mensagem in pagina}
            da_caixa = [m for m in vistas.values() if m.caixa == conversa.caixa]
            avancou = min(vistas, default=None) != antes
            acabou = len(pagina) < MENSAGENS_POR_PAGINA and (avancou or not pagina)
            if not avancou:
                break
        ordenadas = sorted(da_caixa, key=lambda mensagem: (mensagem.criada_em, mensagem.id))
        completa = acabou and len(vistas) == len(da_caixa) <= limite
        return Pagina(tuple(ordenadas[-limite:]), completa)

    def contatos(self, termo: str, paginas: int, prazo: Prazo) -> Pagina[ContatoDaBusca]:
        if not isinstance(termo, str) or not termo.strip():
            raise ValueError("o termo da busca não pode ser vazio")
        _positivo("paginas", paginas)
        if not self.caixas:
            return Pagina((), True)
        vistos: dict[int, ContatoDaBusca] = {}
        recebidos, acabou = 0, False
        for pagina in range(1, paginas + 1):
            params = {"q": termo, "page": pagina, **OPCOES_DA_BUSCA}
            dados = self._transporte.pedir("GET", "/contacts/search", prazo, params=params)
            itens = itens_de(dados)
            recebidos += len(itens)
            for item in itens:
                with suppress(FalhaChatwoot):
                    contato = ler(ContatoDaBusca, item)
                    vistos.setdefault(contato.id, contato)
            if acabou := len(itens) < CONTATOS_POR_PAGINA:
                break
        das_caixas = (c for c in vistos.values() if self.caixas & {caixa.id for caixa in c.caixas})
        return Pagina(tuple(das_caixas), acabou and len(vistos) == recebidos)

    def conversas_do_contato(
        self, contato_id: int, prazo: Prazo, todas_as_caixas: bool = False
    ) -> Pagina[Conversa]:
        if not self.caixas:
            return Pagina((), True)
        if type(contato_id) is not int:
            raise FalhaChatwoot("rota_recusada")
        dados = self._transporte.pedir("GET", f"/contacts/{contato_id}/conversations", prazo)
        lidas = ler_lista(Conversa, dados)
        if any(lida.contato is None or lida.contato.id != contato_id for lida in lidas):
            raise FalhaChatwoot("resposta_invalida")
        da_conta = (lida for lida in lidas if lida.conta == self.conta)
        vistas = (lida for lida in da_conta if todas_as_caixas or lida.caixa in self.caixas)
        permitidas = {lida.numero: lida for lida in vistas}
        return Pagina(tuple(permitidas.values()), len(lidas) < CONVERSAS_POR_CONTATO)

    def nome_da_caixa(self, caixa_id: int, prazo: Prazo) -> str | None:
        if type(caixa_id) is not int or caixa_id not in self.caixas:
            return None
        if time.monotonic() >= self._nomes_valem_ate:
            validade = VALIDADE_DOS_NOMES
            try:
                caixas = ler_lista(Caixa, self._transporte.pedir("GET", "/inboxes", prazo))
                self._nomes = {caixa.id: caixa.nome for caixa in caixas}
            except FalhaChatwoot:
                validade = ESPERA_APOS_FALHA
            self._nomes_valem_ate = time.monotonic() + validade
        return self._nomes.get(caixa_id)
