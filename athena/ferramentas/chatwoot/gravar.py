import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial

import httpx
from sqlalchemy import Connection, Engine

from athena.config.settings import Settings
from athena.ferramentas.chatwoot import avisos, estado, travas
from athena.ferramentas.chatwoot.escrita import (
    ClienteEscrita,
    EscritaRecusada,
    NotaIncerta,
    diferentes,
    resumo_da_nota,
)
from athena.ferramentas.chatwoot.estado import Nota, UltimaGravacao
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.chatwoot.travas import Alvo, TravaChatwoot
from athena.ferramentas.contratos import Celula, EntradaGravacao, SaidaGravacao
from athena.ferramentas.regras import planejar_gravacao_chatwoot

logger = logging.getLogger("athena.chatwoot")

PRAZO_DA_GRAVACAO = 30.0


@dataclass
class Gravacao:
    entrada: EntradaGravacao = field(repr=False)
    cliente: ClienteEscrita
    conexao: Connection
    prazo: Prazo
    gravados: list[str] = field(default_factory=list)
    preservados: list[str] = field(default_factory=list)
    com_agente: bool = False

    def _abrir(self) -> tuple[Alvo, UltimaGravacao]:
        alvo = self.cliente.abrir(self.entrada.conversa_id, self.prazo)
        guardada = estado.ler_ultima(self.conexao, alvo.conversa)
        ultima = estado.com_o_que_chegou(alvo, guardada)
        do_humano = estado.campos_do_humano(self.entrada, alvo, ultima)
        ultima = ultima.model_copy(update={estado.DO_HUMANO: do_humano})
        if ultima != guardada:
            self._salvar(ultima)
        return alvo, ultima

    def _salvar(self, ultima: UltimaGravacao, **mudancas: object) -> UltimaGravacao:
        nova = ultima.model_copy(update=mudancas)
        estado.salvar(self.conexao, self.entrada.conversa_id, nova)
        return nova

    def _escrever[T](
        self, pedir: Callable[[], T], conferir: Callable[[Alvo], object] = lambda _: None
    ) -> T:
        try:
            return pedir()
        except FalhaChatwoot:
            try:
                with suppress(FalhaChatwoot):
                    conferir(self._abrir()[0])
            except TravaChatwoot as trava:
                if trava.motivo == "mensagem_publica":
                    raise
            raise

    def atributos(self) -> None:
        alvo, ultima = self._abrir()
        humanos = estado.atributos_do_humano(self.entrada.atributos, alvo, ultima)
        outros = {"nota_privada": None, "etiquetas": [], "celula": None}
        plano = planejar_gravacao_chatwoot(self.entrada.model_copy(update=outros), humanos)
        novos = {chave: self.entrada.atributos[chave] for chave in plano.gravados}
        certos = ultima.atributos | {k: [valor] for k, valor in novos.items()}
        if mudam := diferentes(alvo.atributos, novos):
            possiveis = {k: [alvo.atributos.get(k), valor] for k, valor in mudam.items()}
            ultima = self._salvar(ultima, atributos=certos | possiveis)
        salvar = partial(self._salvar, ultima, atributos=certos)
        if mudam:
            self._escrever(lambda: self.cliente.gravar_atributos(alvo, mudam, self.prazo, salvar))
        else:
            salvar()
        self.gravados += plano.gravados
        self.preservados += plano.preservados_do_humano

    def etiquetas(self) -> None:
        alvo, ultima = self._abrir()
        tiradas = estado.etiquetas_tiradas(self.entrada.etiquetas, alvo, ultima)
        pedidas = [e for e in dict.fromkeys(self.entrada.etiquetas) if e not in tiradas]
        certas = {*ultima.etiquetas, *pedidas}
        salvar = partial(self._salvar, ultima, etiquetas=sorted(certas))
        if faltam := [e for e in pedidas if e not in alvo.etiquetas]:
            self._salvar(ultima, tentadas=sorted({*ultima.tentadas, *pedidas}))
            self._escrever(
                lambda: self.cliente.acrescentar_etiquetas(alvo, faltam, self.prazo, salvar)
            )
        else:
            salvar()
        self.gravados += map(estado.nome_da_etiqueta, pedidas)
        self.preservados += map(estado.nome_da_etiqueta, sorted(tiradas))

    def celula(self, time: int) -> None:
        self.cliente.conferir_time(time, self.prazo)
        alvo, ultima = self._abrir()
        if estado.celula_do_humano(alvo, ultima):
            self.preservados.append(estado.CELULA)
            return
        if alvo.time != time and alvo.responsavel is not None:
            self.com_agente = True
            return
        if alvo.time != time:
            ultima = self._salvar(ultima, times=[alvo.time, time])
            estado.marcar_troca(self.conexao, alvo.conversa, time)
            salvar = partial(self._salvar, ultima, times=[time])
            self._escrever(
                lambda: self.cliente.definir_time(alvo, time, self.prazo, salvar),
                partial(self._sem_troca, alvo.time),
            )
        else:
            self._salvar(ultima, times=[time])
        self.gravados.append(estado.CELULA)

    def _sem_troca(self, antes: int | None, lido: Alvo) -> None:
        if lido.time == antes:
            self._salvar(estado.ler_ultima(self.conexao, lido.conversa), times=[antes])

    def tentar(self, passo: Callable[[], None], nome: str) -> avisos.Desfecho | None:
        try:
            passo()
        except EscritaRecusada:
            recusa: avisos.Desfecho = "recusado"
        except TravaChatwoot as trava:
            if trava.motivo != "celula_sem_time":
                raise
            recusa = "sem_time"
        else:
            return None
        logger.warning("Conversa %s sem %s (%s)", self.entrada.conversa_id, nome, recusa)
        return recusa

    def mover(self, celula: Celula) -> str:
        recusa = self.tentar(lambda: self.celula(self.cliente.time_da(celula)), "time")
        feito: avisos.Desfecho = "atribuido" if estado.CELULA in self.gravados else "mantido"
        if self.com_agente:
            feito = "com_agente"
        return avisos.linha_do_time(recusa or feito)

    def repasse(self, celula: Celula) -> str | None:
        try:
            time = self.cliente.time_da(celula)
        except TravaChatwoot:
            return avisos.repasse_para(celula.value)
        alvo, _ = self._abrir()
        return None if alvo.time == time else avisos.repasse_para(celula.value)

    def _guardar(self, mensagem: int, sha256: str, nota_id: int | None = None) -> None:
        estado.salvar_nota(self.conexao, self.entrada.conversa_id, mensagem, Nota(sha256, nota_id))

    def _achar(self, alvo: Alvo, mensagem: int, sha256: str) -> bool:
        notas = estado.ler_notas(self.conexao, alvo.conversa)
        outras = [nota for chave, nota in notas.items() if chave != mensagem]
        ids = {nota.id for nota in outras}
        achada = self.cliente.achar_nota(alvo, sha256, mensagem, ids, self.prazo)
        if achada and Nota(sha256) in outras:
            raise NotaIncerta
        if achada:
            self._guardar(mensagem, sha256, achada)
        return achada is not None

    def nota(self, texto: str, mensagem: int) -> None:
        alvo, _ = self._abrir()
        anterior = estado.ler_notas(self.conexao, alvo.conversa).get(mensagem)
        sha256 = resumo_da_nota(texto)
        if self.entrada.reclassificada and (anterior is None or anterior.sha256 != sha256):
            ja_saiu, anterior = self._achar(alvo, mensagem, sha256), None
        else:
            ja_saiu = anterior and (anterior.id or self._achar(alvo, mensagem, anterior.sha256))
        if not ja_saiu:
            if anterior:
                alvo, _ = self._abrir()
            self._guardar(mensagem, sha256)
            nota_id = self._escrever(
                lambda: self.cliente.nota_privada(
                    alvo, texto, self.prazo, self.entrada.rastreios_do_caso
                ),
                lambda lido: self._achar(lido, mensagem, sha256),
            )
            self._guardar(mensagem, sha256, nota_id)
        self.gravados.append("nota_privada")

    def resolver(self) -> None:
        alvo, _ = self._abrir()
        self._escrever(lambda: self.cliente.resolver(alvo, self.prazo))
        self.gravados.append("resolvida")

    def leitura(self) -> None:
        with suppress(TravaChatwoot):
            travas.conferir_atributos(self.entrada.leitura)
            ultima = estado.ler_ultima(self.conexao, self.entrada.conversa_id)
            self._salvar(estado.com_a_leitura(ultima, self.entrada.leitura))


def chatwoot_gravar(
    entrada: EntradaGravacao, cliente: ClienteEscrita, engine: Engine
) -> SaidaGravacao:
    travas.conferir_atributos(entrada.atributos)
    travas.conferir_etiquetas(entrada.etiquetas)
    nota, mensagem = entrada.nota_privada, entrada.mensagem_id
    if nota:
        travas.conferir_nota(nota, entrada.rastreios_do_caso)
        if mensagem is None:
            raise TravaChatwoot("nota_sem_mensagem")
    with estado.trava_da_conversa(engine, entrada.conversa_id) as conexao:
        gravacao = Gravacao(entrada, cliente, conexao, Prazo(PRAZO_DA_GRAVACAO))
        if entrada.atributos:
            gravacao.atributos()
        if entrada.etiquetas and gravacao.tentar(gravacao.etiquetas, "etiquetas"):
            pedidas = ", ".join(dict.fromkeys(entrada.etiquetas))
            aviso = avisos.ETIQUETAS_RECUSADAS.format(etiquetas=pedidas)
            nota = nota and avisos.anotar(nota, aviso, secao=avisos.ATENCAO)
        if entrada.celula:
            linha = gravacao.mover(entrada.celula)
            nota = nota and avisos.anotar(nota, linha)
        pedida = entrada.repasse or (entrada.celula if gravacao.com_agente else None)
        if nota and pedida and (repasse := gravacao.repasse(pedida)):
            nota = avisos.anotar(nota, repasse)
        if nota and mensagem:
            gravacao.nota(nota, mensagem)
        if entrada.resolver and cliente.resolve:
            gravacao.resolver()
        if entrada.leitura:
            gravacao.leitura()
    return SaidaGravacao(gravados=gravacao.gravados, preservados_do_humano=gravacao.preservados)


def gravar_com(
    settings: Settings, engine: Engine, entrada: EntradaGravacao, http: httpx.Client | None = None
) -> SaidaGravacao:
    return chatwoot_gravar(entrada, ClienteEscrita(settings, http), engine)
