import re
import unicodedata
from collections.abc import Mapping, Sequence, Set
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import NamedTuple

from athena.ferramentas.celula import devolucao_nao_lida, ja_devolveu
from athena.ferramentas.contratos import (
    Canal,
    Celula,
    Classificacao,
    EntradaChecagem,
    EntradaFlood,
    EntradaGravacao,
    EntradaOferta,
    EntradaRisco,
    FichaPedido,
    Mensagem,
    Oferta,
    Prioridade,
    Risco,
    SaidaChecagem,
    SaidaFlood,
    SaidaGravacao,
)
from athena.ferramentas.ficha import desfecho_do_valor

JANELA_DUPLICADA = timedelta(minutes=10)
JANELA_RAJADA = timedelta(seconds=60)
LIMITE_RAJADA = 5
JANELA_DE_CONVERSAS = timedelta(hours=1)

MOTIVOS_SO_HUMANO = {"saude", "confianca_fraude", "compra_nao_reconhecida"}
PESO_DA_CELULA = {Celula.SAC: 0, Celula.RETENCAO: 1, Celula.BKO: 2}
CELULA_POR_MOTIVO = {
    "cancelamento_sem_motivo": Celula.RETENCAO,
    "arrependimento": Celula.RETENCAO,
    "cobranca_preco": Celula.RETENCAO,
    "produto_nao_funcionou": Celula.RETENCAO,
    "confianca_fraude": Celula.RETENCAO,
    "compra_nao_reconhecida": Celula.RETENCAO,
    "saude": Celula.RETENCAO,
    "acompanhamento_reembolso": Celula.RETENCAO,
    "entrega_pedido": Celula.SAC,
    "duvida_uso": Celula.SAC,
    "compra_checkout": Celula.SAC,
    "comunicacao_cadastro": Celula.SAC,
    "sem_demanda": Celula.SAC,
    "ruido": Celula.SAC,
    "outro": Celula.SAC,
}


class Faixa(NamedTuple):
    irritado: bool
    recusas_minimas: int
    percentual: Decimal
    precisa_humano: bool


FAIXAS_DE_OFERTA = (
    Faixa(False, 0, Decimal("0.05"), False),
    Faixa(False, 1, Decimal("0.10"), False),
    Faixa(False, 2, Decimal("0.15"), False),
    Faixa(False, 3, Decimal("0.20"), False),
    Faixa(False, 4, Decimal("0.25"), False),
    Faixa(False, 5, Decimal("0.30"), False),
    Faixa(False, 6, Decimal("0.30"), True),
    Faixa(True, 0, Decimal("0.15"), False),
    Faixa(True, 1, Decimal("0.20"), False),
    Faixa(True, 2, Decimal("0.25"), False),
    Faixa(True, 3, Decimal("0.30"), False),
    Faixa(True, 4, Decimal("0.30"), True),
)

PESOS_DO_RISCO = {
    "valor": Decimal("0.30"),
    "ameaca_disputa": Decimal("0.25"),
    "exposicao_reembolso": Decimal("0.15"),
    "irritacao": Decimal("0.15"),
    "tempo_acima_sla": Decimal("0.10"),
    "irritacao_subindo": Decimal("0.05"),
}
CORTES_DE_PRIORIDADE = {Prioridade.P0: 0.70, Prioridade.P1: 0.50, Prioridade.P2: 0.30}
VALOR_NO_TETO_USD = Decimal(320)
EXPOSICAO_POR_DESFECHO = {
    "sem_estorno": Decimal(1),
    "estorno_parcial": Decimal("0.5"),
    "estorno_com_restocking": Decimal("0.5"),
    "estorno_total": Decimal(0),
}
MAIOR_IRRITACAO = 5
SLA_MINUTOS = 15
MINUTOS_ACIMA_DO_SLA_NO_TETO = 15
MENSAGENS_DE_IRRITACAO_SUBINDO = 3
MOTIVOS_DE_FRAUDE = frozenset({"compra_nao_reconhecida"})
ETIQUETA_DE_FRAUDE = "ia-fraude"

JARGAO_INTERNO = ("chargeback", "gateway", "sla", "status pending", "trv", "upsell", "crm")
LIMITE_SMS = 1500
CATEGORIAS_INVISIVEIS = {"Cf", "Mn", "Me"}
MARCACAO = "*_~`"
MENOS = "\u2212"
SIMBOLO = r"(?:(?:USD?|U)?[ \t]?(?<!\bR)\$|USDs?(?![a-z]))"
PALAVRA = r"(?:(?:U\.?S\.?|American)[\s-])?(?:dollars?|bucks?|d[óo]lar(?:es)?)\b"
NUMERO = r"\d++(?:(?:[ \t]?[.,]++|[ '’](?=\d{3}(?!\d)))\d++){0,15}+"
LETRAS = rf"(?!{SIMBOLO}|{PALAVRA}|US\b)[a-z]\w{{0,20}}"
MILHARES = (
    r"hundreds?|thousands?|(?:m|b|tr)illions?|grand(?! total)"
    r"|mi|bi|tri|mil|centenas?|(?:m|b|tr)ilh\w+"
)
ESCALA = (
    rf"(?:{LETRAS}|(?:(?:[ \t-]{{0,2}}(?:[kmbt]|mm|[mb]n)|[\s-]{{0,3}}(?:{MILHARES}))\b)++)"
    r"(?:\s(?:de|of)\b)?"
)
VAO = r"[ \t]*+(?:[-\n][ \t]*+)?"
QUANTIDADE = (
    rf"(?:\d++(?:{LETRAS})?|{NUMERO}(?=[ \t]*+(?:\n|- )))(?:[ \t]*+-)?\s++"
    rf"{SIMBOLO}[ \t]*+[.,]?\d"
)
VALOR_EM_DOLAR = re.compile(
    rf"(?<!\d)(?!{QUANTIDADE})((?:(?<![\w.,])[.,])?{NUMERO})({ESCALA})?{VAO}"
    rf"(?:{SIMBOLO}(?:[ \t]*+-?([.,]*+{NUMERO})({ESCALA})?)?|{PALAVRA})"
    rf"|{SIMBOLO}[\s+-]*+([.,]*+{NUMERO})({ESCALA})?",
    re.I,
)
VALOR_LEGIVEL = re.compile(
    r"(0|[1-9]\d{0,11}|[1-9]\d{0,2}([.,])\d{3}(?:\2\d{3}){0,2})?(?:(?!\2)[.,](\d{1,2}))?"
)


def guarda_flood(entrada: EntradaFlood, recentes: list[Mensagem]) -> SaidaFlood:
    atual = entrada.mensagem
    do_contato = [m for m in recentes if m.contato_id == atual.contato_id]
    texto = atual.texto.strip().lower()
    for anterior in do_contato:
        perto = atual.recebida_em - anterior.recebida_em <= JANELA_DUPLICADA
        if perto and anterior.texto.strip().lower() == texto:
            return SaidaFlood(barrada=True, motivo="duplicada")
    na_janela = [m for m in do_contato if atual.recebida_em - m.recebida_em <= JANELA_RAJADA]
    if len(na_janela) + 1 >= LIMITE_RAJADA:
        return SaidaFlood(barrada=True, motivo="rajada")
    return SaidaFlood(barrada=False)


def rajada_de_conversas(
    conversa_id: int,
    agora: datetime,
    abertas: Mapping[int, datetime],
    por_hora: int,
    por_dia: int,
) -> bool:
    todas = {conversa_id: agora} | dict(abertas)
    dia = agora.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    for inicio, limite in ((agora - JANELA_DE_CONVERSAS, por_hora), (dia, por_dia)):
        janela = {conversa: em for conversa, em in todas.items() if em >= inicio}
        primeira = min(janela, key=lambda conversa: (janela[conversa], conversa), default=None)
        if conversa_id in janela and len(janela) >= limite and conversa_id != primeira:
            return True
    return False


def remetente_de_sistema(email: str | None, sistemas: Set[str]) -> bool:
    endereco = (email or "").strip().lower()
    dominio = endereco.rpartition("@")[2]
    return bool(endereco) and any(
        endereco == sistema
        if "@" in sistema
        else dominio == sistema or dominio.endswith(f".{sistema}")
        for sistema in sistemas
    )


def calcular_risco(entrada: EntradaRisco) -> Risco:
    fatores = fatores_do_risco(entrada)
    lidos = {nome: fator for nome, fator in fatores.items() if fator is not None}
    leitura = {
        "fatores": {nome: round(float(fator), 4) for nome, fator in lidos.items()},
        "sem_leitura": [nome for nome in fatores if nome not in lidos],
    }
    return priorizar_risco(entrada, pontuar_risco(lidos)).model_copy(update=leitura)


def priorizar_risco(entrada: EntradaRisco, score: float) -> Risco:
    prioridade = (
        Prioridade.P0
        if score >= CORTES_DE_PRIORIDADE[Prioridade.P0]
        else Prioridade.P1
        if score >= CORTES_DE_PRIORIDADE[Prioridade.P1]
        else Prioridade.P2
        if score >= CORTES_DE_PRIORIDADE[Prioridade.P2]
        else Prioridade.P3
    )
    lida = entrada.classificacao
    celula = definir_celula(lida.motivo, lida.submotivo, lida=entrada.celula_lida)
    gravada = entrada.celula_gravada
    if PESO_DA_CELULA.get(gravada, 0) > PESO_DA_CELULA.get(celula, len(PESO_DA_CELULA)):
        celula = gravada
    return Risco(score=score, prioridade=prioridade, celula=celula)


def definir_oferta(entrada: EntradaOferta) -> Oferta:
    base = entrada.ficha.valor_sem_taxas_usd
    do_humor = [f for f in FAIXAS_DE_OFERTA if f.irritado == entrada.irritado]
    faixa = max(f for f in do_humor if f.recusas_minimas <= entrada.recusas_anteriores)
    humano = (
        faixa.precisa_humano or entrada.motivo in MOTIVOS_SO_HUMANO or entrada.ficha.base_incompleta
    )
    valor = (base * faixa.percentual).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return Oferta(
        percentual=faixa.percentual, valor_usd=valor, base_usd=base, precisa_humano=humano
    )


def definir_celula(
    motivo: str | None,
    submotivo: str | None = None,
    da_48h: bool = False,
    lida: Celula | None = None,
) -> Celula:
    if da_48h:
        return Celula.H48
    if lida:
        return lida
    if ja_devolveu(motivo, submotivo) or devolucao_nao_lida(motivo, submotivo):
        return Celula.BKO
    if CELULA_POR_MOTIVO.get(motivo or "") == Celula.RETENCAO:
        return Celula.RETENCAO
    return Celula.SAC


def ate_um(parte: Decimal) -> Decimal:
    return min(max(parte, Decimal(0)), Decimal(1))


def exposicao_a_reembolso(ficha: FichaPedido) -> Decimal:
    desfecho = ficha.desfecho
    if desfecho == "disputa":
        desfecho = desfecho_do_valor(ficha.valor_cobrado_usd, ficha.estornado_usd)
    return EXPOSICAO_POR_DESFECHO[desfecho]


def sinal_lido(sinal: bool | None) -> Decimal | None:
    return None if sinal is None else Decimal(sinal)


def fatores_do_risco(entrada: EntradaRisco) -> dict[str, Decimal | None]:
    ficha, irritacao = entrada.ficha, entrada.irritacao
    acima_do_sla = Decimal(str(entrada.minutos_sem_resposta)) - SLA_MINUTOS
    return {
        "valor": ate_um(ficha.valor_cobrado_usd / VALOR_NO_TETO_USD) if ficha else None,
        "ameaca_disputa": sinal_lido(entrada.ameaca_disputa),
        "exposicao_reembolso": exposicao_a_reembolso(ficha) if ficha else None,
        "irritacao": Decimal(irritacao - 1) / (MAIOR_IRRITACAO - 1) if irritacao else None,
        "tempo_acima_sla": ate_um(acima_do_sla / MINUTOS_ACIMA_DO_SLA_NO_TETO),
        "irritacao_subindo": sinal_lido(entrada.irritacao_subindo),
    }


def pontuar_risco(lidos: Mapping[str, Decimal]) -> float:
    soma = sum((PESOS_DO_RISCO[nome] * fator for nome, fator in lidos.items()), Decimal(0))
    return float(soma.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def irritacao_subindo(atual: int | None, anteriores: Sequence[int | None] | None) -> bool | None:
    if anteriores is None:
        return None
    niveis = [*reversed(anteriores[: MENSAGENS_DE_IRRITACAO_SUBINDO - 1]), atual]
    if len(niveis) < MENSAGENS_DE_IRRITACAO_SUBINDO:
        return False
    if None in niveis:
        return None
    return all(antes < depois for antes, depois in zip(niveis, niveis[1:], strict=False))


def caso_de_fraude(classificacao: Classificacao) -> bool:
    return classificacao.motivo in MOTIVOS_DE_FRAUDE


def ler_numero(texto: str) -> Decimal | None:
    partes = VALOR_LEGIVEL.fullmatch(texto)
    if not partes:
        return None
    inteiro, _, centavos = partes.groups(default="0")
    return Decimal(f"{re.sub('[.,]', '', inteiro)}.{centavos}")


def limpar(texto: str) -> str:
    linhas = unicodedata.normalize("NFKC", texto).splitlines()
    return "".join(
        "-" if letra == MENOS or unicodedata.category(letra) == "Pd" else letra
        for letra in "\n".join(linhas)
        if letra not in MARCACAO and unicodedata.category(letra) not in CATEGORIAS_INVISIVEIS
    )


def valores_em_dolar(texto: str) -> set[Decimal | None]:
    return {
        None if escala else ler_numero(numero)
        for achado in VALOR_EM_DOLAR.findall(limpar(texto))
        for numero, escala in zip(achado[::2], achado[1::2], strict=True)
        if numero
    }


def checar_resposta(
    entrada: EntradaChecagem, valores_conhecidos: Set[Decimal] = frozenset()
) -> SaidaChecagem:
    problemas: list[str] = []
    minusculo = entrada.texto.lower()
    for termo in JARGAO_INTERNO:
        if re.search(rf"\b{re.escape(termo)}\b", minusculo):
            problemas.append(f"jargão interno no texto ao cliente: {termo}")
    if entrada.canal == Canal.SMS and len(entrada.texto) > LIMITE_SMS:
        problemas.append(f"SMS com {len(entrada.texto)} caracteres; o limite é {LIMITE_SMS}")
    valores = valores_em_dolar(entrada.texto)
    permitidos = set(valores_conhecidos)
    if entrada.oferta:
        permitidos |= {entrada.oferta.valor_usd, entrada.oferta.base_usd}
    if entrada.ficha:
        ficha = entrada.ficha
        permitidos |= {ficha.valor_cobrado_usd, ficha.valor_sem_taxas_usd, ficha.estornado_usd}
    if valores and not permitidos:
        problemas.append("texto cita valor em dólar sem ficha do pedido")
    else:
        if None in valores:
            problemas.append("texto cita valor em dólar que não dá para ler com certeza")
        for valor in sorted(v for v in valores - permitidos if v is not None):
            problemas.append(f"valor US$ {valor:.2f} não vem da oferta nem da ficha")
    return SaidaChecagem(aprovada=not problemas, problemas=problemas)


def planejar_gravacao_chatwoot(
    entrada: EntradaGravacao, editados_pelo_humano: set[str]
) -> SaidaGravacao:
    gravados = [chave for chave in entrada.atributos if chave not in editados_pelo_humano]
    preservados = [chave for chave in entrada.atributos if chave in editados_pelo_humano]
    if entrada.nota_privada:
        gravados.append("nota_privada")
    if entrada.celula and "celula" not in editados_pelo_humano:
        gravados.append("celula")
    gravados.extend(f"etiqueta:{e}" for e in entrada.etiquetas)
    return SaidaGravacao(gravados=gravados, preservados_do_humano=preservados)
