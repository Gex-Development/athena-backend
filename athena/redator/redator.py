import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import httpx

from athena.ia.estruturado import Uso
from athena.ia.openrouter import ErroBloqueante, ErroModelo
from athena.ia.texto import TextoDoModelo, completar
from athena.redator.briefing import Briefing
from athena.redator.conferencias import Problema, ler_blocos
from athena.redator.configuracao import ConfiguracaoRedator
from athena.redator.grafia import corrigir_grafia
from athena.redator.instrucao import montar_correcao, montar_pedido, montar_sistema
from athena.redator.pedidos import pendencia, sem_o_pedido
from athena.redator.rascunho import conferir_rascunho

TENTATIVAS = 2
ESPERA_POR_TENTATIVA = 45
PARADA_NORMAL = "stop"
SINAIS = r"(?:[^\w\n]|_)*+"
FALTA = re.compile(rf"^{SINAIS}FALTA(?:[^\w\n:]|_)*+:{SINAIS}([^\W_].*)$", re.M)
MARCAS_DO_FIM = " \t\r*_`"
CORTADO = "O texto parou antes do fim. Escreva mais curto."
ESPANHOL_PARCIAL = "conferência automática do espanhol é parcial: revise o texto antes de enviar"
SEM_TEXTO = "(sem texto)"

Escrever = Callable[[list[dict[str, str]]], TextoDoModelo]


@dataclass(frozen=True)
class Redacao:
    rascunho: tuple[str, str] | None = field(default=None, repr=False)
    falta: str | None = field(default=None, repr=False)
    aviso: str | None = field(default=None, repr=False)
    problemas: tuple[Problema, ...] = ()
    usos: tuple[Uso, ...] = ()
    falha: ErroModelo | None = field(default=None, repr=False)

    @property
    def aprovada(self) -> bool:
        return self.rascunho is not None and not self.problemas

    @property
    def texto_cliente(self) -> str | None:
        return self.rascunho[0] if self.rascunho and self.aprovada else None

    @property
    def texto_revisao(self) -> str | None:
        return self.rascunho[1] if self.rascunho and self.aprovada else None


def escrever_com(
    configuracao: ConfiguracaoRedator, *, chave: str | None, cliente: httpx.Client | None = None
) -> Escrever:
    def escrever(mensagens: list[dict[str, str]]) -> TextoDoModelo:
        return completar(
            mensagens,
            modelo=configuracao.modelo,
            max_tokens=configuracao.max_tokens,
            temperatura=configuracao.temperatura,
            esforco=configuracao.esforco,
            chave=chave,
            cliente=cliente,
            tentativas=1,
            espera=ESPERA_POR_TENTATIVA,
        )

    return escrever


def avaliar(
    resposta: TextoDoModelo, briefing: Briefing, padroes: str, usos: tuple[Uso, ...]
) -> Redacao:
    lidos = ler_blocos(resposta.conteudo)
    if falta := FALTA.search("\n".join(lidos) if lidos else resposta.conteudo):
        return Redacao(falta=falta[1].rstrip(MARCAS_DO_FIM), usos=usos)
    blocos = [
        corrigir_grafia(bloco, briefing.assinatura, posicao > 0 or briefing.idioma != "es")
        for posicao, bloco in enumerate(lidos)
    ]
    problemas = conferir_rascunho(blocos, briefing, padroes)
    if resposta.motivo_parada != PARADA_NORMAL:
        problemas.append(Problema("cortado", CORTADO))
    rascunho = (blocos[0], blocos[1]) if len(blocos) == 2 else None
    return Redacao(rascunho=rascunho, problemas=tuple(problemas), usos=usos)


def redigir(briefing: Briefing, escrever: Escrever, padroes: str) -> Redacao:
    pendente = pendencia(briefing)
    parcial = ESPANHOL_PARCIAL if briefing.idioma == "es" else None
    redacao = tentar(sem_o_pedido(briefing) if pendente else briefing, escrever, padroes)
    return replace(redacao, aviso=" ".join(filter(None, (pendente, parcial))) or None)


def tentar(briefing: Briefing, escrever: Escrever, padroes: str) -> Redacao:
    mensagens = [
        {"role": "system", "content": montar_sistema(padroes, briefing.personalizacao)},
        {"role": "user", "content": montar_pedido(briefing)},
    ]
    redacao = Redacao()
    for _ in range(TENTATIVAS):
        try:
            resposta = escrever(mensagens)
        except ErroBloqueante:
            raise
        except ErroModelo as falha:
            if not redacao.usos:
                raise
            perdido = Uso(None, getattr(falha, "custo_usd", None), None, None)
            return replace(redacao, usos=(*redacao.usos, perdido), falha=falha)
        redacao = avaliar(resposta, briefing, padroes, (*redacao.usos, resposta.uso))
        if redacao.aprovada or redacao.falta:
            return redacao
        mensagens += [
            {"role": "assistant", "content": resposta.conteudo or SEM_TEXTO},
            {"role": "user", "content": montar_correcao(redacao.problemas)},
        ]
    return redacao
