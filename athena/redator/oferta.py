import re
from decimal import Decimal

from athena.ferramentas.contratos import Oferta
from athena.ferramentas.regras import VALOR_EM_DOLAR, ler_numero, limpar, valores_em_dolar
from athena.redator.briefing import Briefing
from athena.redator.conferencias import Problema
from athena.redator.dinheiro import (
    Valores,
    em_centavos,
    frases,
    promessas_abertas,
    valores_do_frete,
    valores_fora_do_lugar,
)
from athena.redator.fatos import fatos_internos
from athena.redator.identificadores import NUMERO_LONGO, sem_identificadores
from athena.redator.numeros import NUMERO, PERCENTUAL, numeros_soltos, percentuais_fora_da_oferta
from athena.redator.pedidos import pedido_da_oferta
from athena.redator.promessa import legivel, normalizar, promete


def lidos(numeros: list[str]) -> frozenset[Decimal]:
    valores = (ler_numero(numero.lstrip("0") or "0") for numero in numeros)
    return frozenset(valor for valor in valores if valor is not None)


def percentuais(texto: str | None) -> frozenset[Decimal]:
    achados = PERCENTUAL.finditer(normalizar(sem_identificadores(texto or "")))
    return lidos([n for achado in achados for n in re.findall(NUMERO, achado[1] or "")])


def percentuais_permitidos(briefing: Briefing) -> frozenset[Decimal]:
    if briefing.oferta:
        return frozenset({briefing.oferta.percentual * 100})
    return percentuais(briefing.macro_do_analista)


def dolares(texto: str) -> frozenset[Decimal]:
    return frozenset(valor for valor in valores_em_dolar(texto) if valor is not None)


def valores_do_caso(briefing: Briefing, padroes: str) -> Valores:
    livres = [briefing.objetivo, briefing.situacao, briefing.extras, briefing.macro_do_analista]
    afirmado = "\n".join(filter(None, [*livres, *(p.situacao for p in briefing.pedidos)]))
    pares = [(p.valor_sem_taxas_usd, p.valor_cobrado_usd) for p in briefing.pedidos]
    sem_codigo = {"codigo": "", "rastreio": None}
    pedidos = tuple(p.model_copy(update=sem_codigo) for p in briefing.pedidos)
    internos = fatos_internos(briefing.model_copy(update={"pedidos": pedidos}))
    fatos = limpar(sem_identificadores(internos))
    for padrao in (VALOR_EM_DOLAR, PERCENTUAL, NUMERO_LONGO):
        fatos = padrao.sub(" ", fatos)
    return Valores(
        oferta=briefing.oferta,
        dos_pedidos=frozenset(em_centavos(v) for par in pares for v in par if v is not None),
        do_caso=dolares(afirmado),
        do_cliente=dolares(briefing.mensagens_do_cliente),
        do_frete=valores_do_frete(padroes),
        quantidades=lidos(numeros_soltos(fatos)),
    )


def escrito(codigo: str) -> str:
    return legivel(codigo).strip("# ").upper()


def pedidos_citados(frase: str, codigos: list[str]) -> set[str]:
    juntos = "|".join(map(re.escape, sorted(filter(None, codigos), key=len, reverse=True)))
    citado = rf"(?<![A-Za-z0-9])(?:{juntos})(?:-[A-Za-z]?[0-9]+)?(?![A-Za-z0-9])"
    return {achado[0].upper() for achado in re.finditer(citado, frase, re.I)}


def oferece(frase: str, oferta: Oferta) -> bool:
    valor = em_centavos(oferta.valor_usd)
    sem_taxa = " ".join(percentuais_fora_da_oferta(frase, frozenset()))
    if oferta.percentual * 100 in percentuais(sem_taxa) or valor in valores_em_dolar(frase):
        return True
    return promete(frase) and valor in lidos(numeros_soltos(sem_identificadores(frase)))


def pedido_trocado(bloco: str, briefing: Briefing) -> bool:
    if not briefing.oferta or len(briefing.pedidos) < 2:
        return False
    codigos = [escrito(pedido.codigo) for pedido in briefing.pedidos]
    pedido = pedido_da_oferta(briefing)
    alvo = escrito(pedido.codigo) if pedido else ""
    anterior: set[str] = set()
    for frase in frases(bloco):
        citados = pedidos_citados(frase, codigos)
        if not oferece(frase, briefing.oferta):
            anterior = citados
            continue
        anterior = citados or anterior
        if not alvo or codigos.count(alvo) > 1 or anterior != {alvo}:
            return True
    return False


def conferir_oferta_do_texto(bloco: str, briefing: Briefing, valores: Valores) -> list[Problema]:
    problemas = []
    descritivos = percentuais(briefing.ficha_do_produto) | percentuais(fatos_internos(briefing))
    if fora := percentuais_fora_da_oferta(bloco, percentuais_permitidos(briefing), descritivos):
        problemas.append(
            Problema(
                "oferta",
                f"Percentual que não é o da oferta: {', '.join(fora)}. Use o percentual do "
                "campo oferta; sem esse campo, não ofereça nada.",
            )
        )
    if promessas_abertas(bloco):
        problemas.append(
            Problema("oferta", "Você prometeu parte ou o total do valor. Diga só a oferta exata.")
        )
    if pedido_trocado(bloco, briefing):
        problemas.append(
            Problema("oferta", "Na frase da oferta, cite o código do pedido da oferta, e só ele.")
        )
    if trocados := valores_fora_do_lugar(bloco, valores):
        problemas.append(
            Problema(
                "checagem",
                f"Valores fora do lugar: {', '.join(trocados)}. Na frase de oferta ou reembolso só "
                "entra o valor da oferta. Valor que o cliente citou só pode ser reconhecido, em "
                "frase própria, sem promessa.",
            )
        )
    return problemas
