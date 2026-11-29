from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field

from sqlalchemy import Connection, Engine

from athena.ferramentas.chatwoot import estado, travas
from athena.ferramentas.chatwoot.escrita import ClienteEscrita, diferentes, resumo_da_nota
from athena.ferramentas.chatwoot.estado import Nota, UltimaGravacao
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.chatwoot.travas import Alvo, TravaChatwoot
from athena.ferramentas.contratos import EntradaGravacao, SaidaGravacao
from athena.ferramentas.regras import planejar_gravacao_chatwoot

PRAZO_DA_GRAVACAO = 30.0


@dataclass
class Gravacao:
    entrada: EntradaGravacao = field(repr=False)
    cliente: ClienteEscrita
    conexao: Connection
    prazo: Prazo
    gravados: list[str] = field(default_factory=list)
    preservados: list[str] = field(default_factory=list)

    def _abrir(self) -> tuple[Alvo, UltimaGravacao]:
        alvo = self.cliente.abrir(self.entrada.conversa_id, self.prazo)
        return alvo, estado.ler_ultima(self.conexao, alvo.conversa)

    def _salvar(self, ultima: UltimaGravacao, **mudancas: object) -> UltimaGravacao:
        nova = ultima.model_copy(update=mudancas)
        estado.salvar(self.conexao, self.entrada.conversa_id, nova)
        return nova

    def _escrever[T](self, pedir: Callable[[], T], conferir: Callable[[Alvo], object]) -> T:
        try:
            return pedir()
        except FalhaChatwoot:
            with suppress(FalhaChatwoot, TravaChatwoot):
                conferir(self._abrir()[0])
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
            ultima = self._salvar(ultima, atributos=ultima.atributos | possiveis)
            self._escrever(
                lambda: self.cliente.gravar_atributos(alvo, mudam, self.prazo),
                lambda lido: self._salvar(
                    ultima,
                    atributos=certos | {k: possiveis[k] for k in diferentes(lido.atributos, mudam)},
                ),
            )
        self._salvar(ultima, atributos=certos)
        self.gravados += plano.gravados
        self.preservados += plano.preservados_do_humano

    def etiquetas(self) -> None:
        alvo, ultima = self._abrir()
        tiradas = estado.etiquetas_tiradas(self.entrada.etiquetas, alvo, ultima)
        pedidas = [e for e in dict.fromkeys(self.entrada.etiquetas) if e not in tiradas]
        certas = {*ultima.etiquetas, *pedidas}
        if faltam := [e for e in pedidas if e not in alvo.etiquetas]:
            self._escrever(
                lambda: self.cliente.acrescentar_etiquetas(alvo, faltam, self.prazo),
                lambda lido: self._salvar(
                    ultima, etiquetas=sorted(certas & {*ultima.etiquetas, *lido.etiquetas})
                ),
            )
        self._salvar(ultima, etiquetas=sorted(certas))
        self.gravados += [f"etiqueta:{e}" for e in pedidas]
        self.preservados += [f"etiqueta:{e}" for e in sorted(tiradas)]

    def celula(self, time: int) -> None:
        self.cliente.conferir_time(time, self.prazo)
        alvo, ultima = self._abrir()
        if estado.celula_do_humano(alvo, ultima):
            self.preservados.append("celula")
            return
        if alvo.time != time:
            ultima = self._salvar(ultima, times=[alvo.time, time])
            self._escrever(
                lambda: self.cliente.definir_time(alvo, time, self.prazo),
                lambda lido: lido.time == time and self._salvar(ultima, times=[time]),
            )
        self._salvar(ultima, times=[time])
        self.gravados.append("celula")

    def _guardar(self, mensagem: int, sha256: str, nota_id: int | None = None) -> None:
        estado.salvar_nota(self.conexao, self.entrada.conversa_id, mensagem, Nota(sha256, nota_id))

    def _achar(self, alvo: Alvo, mensagem: int, sha256: str) -> bool:
        notas = estado.ler_notas(self.conexao, alvo.conversa)
        outras = {nota.id for chave, nota in notas.items() if chave != mensagem}
        achada = self.cliente.achar_nota(alvo, sha256, mensagem, outras, self.prazo)
        if achada:
            self._guardar(mensagem, sha256, achada)
        return achada is not None

    def nota(self, texto: str, mensagem: int) -> None:
        alvo, _ = self._abrir()
        anterior = estado.ler_notas(self.conexao, alvo.conversa).get(mensagem)
        ja_saiu = anterior and (anterior.id or self._achar(alvo, mensagem, anterior.sha256))
        if not ja_saiu:
            if anterior:
                alvo, _ = self._abrir()
            sha256 = resumo_da_nota(texto)
            self._guardar(mensagem, sha256)
            nota_id = self._escrever(
                lambda: self.cliente.nota_privada(alvo, texto, self.prazo),
                lambda lido: self._achar(lido, mensagem, sha256),
            )
            self._guardar(mensagem, sha256, nota_id)
        self.gravados.append("nota_privada")


def chatwoot_gravar(
    entrada: EntradaGravacao, cliente: ClienteEscrita, engine: Engine
) -> SaidaGravacao:
    travas.conferir_atributos(entrada.atributos)
    travas.conferir_etiquetas(entrada.etiquetas)
    nota, mensagem = entrada.nota_privada, entrada.mensagem_id
    if nota:
        travas.conferir_nota(nota)
        if mensagem is None:
            raise TravaChatwoot("nota_sem_mensagem")
    time = cliente.time_da(entrada.celula) if entrada.celula else None
    with estado.trava_da_conversa(engine, entrada.conversa_id) as conexao:
        gravacao = Gravacao(entrada, cliente, conexao, Prazo(PRAZO_DA_GRAVACAO))
        if entrada.atributos:
            gravacao.atributos()
        if entrada.etiquetas:
            gravacao.etiquetas()
        if time:
            gravacao.celula(time)
        if nota and mensagem:
            gravacao.nota(nota, mensagem)
    return SaidaGravacao(gravados=gravacao.gravados, preservados_do_humano=gravacao.preservados)
