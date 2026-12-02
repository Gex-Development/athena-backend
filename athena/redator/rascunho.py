import re
from collections.abc import Sequence

from athena.ferramentas.contratos import Canal, EntradaChecagem
from athena.ferramentas.regras import checar_resposta
from athena.redator.briefing import Briefing
from athena.redator.conferencias import ORDEM, Problema, conferir_formato
from athena.redator.fatos import fatos_internos
from athena.redator.identificadores import identificadores_sem_fonte, sem_codigos
from athena.redator.numeros import numeros_com_unidade, numeros_sem_fonte, valores_mal_formatados
from athena.redator.oferta import conferir_oferta_do_texto, valores_do_caso
from athena.redator.prazos import prazos_sem_fonte

PRAZO = (
    "Prazos que não vêm do briefing nem dos Padrões: {}. Prazo que só o cliente citou pode ser "
    "reconhecido, nunca confirmado."
)
NUMERO = (
    "Números sem fonte no briefing nem nos Padrões: {}. Tire cada um ou troque pelo dado do "
    "briefing; não invente prazo, quantidade ou valor."
)
IDENTIFICADOR = "Identificadores que não estão no briefing: {}. Use só os do briefing."
ESPECIALISTA = re.compile(r"especialista do produto|product specialist", re.I)
SEM_PRODUTO = (
    'Sem produto no briefing, a assinatura não cita "Especialista do Produto" nem "Product '
    'Specialist": a primeira linha é só o nome de quem assina.'
)


def conferir_fatos(texto: str, briefing: Briefing, padroes: str) -> list[Problema]:
    internos = fatos_internos(briefing)
    cliente, ficha = briefing.mensagens_do_cliente, briefing.ficha_do_produto or ""
    regras = f"{padroes}\n{briefing.personalizacao or ''}"
    nossas = f"{internos}\n{ficha}\n{regras}"
    proprias = f"{internos}\n{ficha}\n{sem_codigos(padroes)}\n{briefing.personalizacao or ''}"
    de_numero = "\n".join([internos, cliente, ficha, numeros_com_unidade(regras)])
    problemas = []
    if fora := prazos_sem_fonte(texto, nossas, cliente):
        problemas.append(Problema("prazo", PRAZO.format(", ".join(fora))))
    if fora := numeros_sem_fonte(texto, de_numero):
        problemas.append(Problema("numero", NUMERO.format(", ".join(fora))))
    if fora := identificadores_sem_fonte(texto, f"{proprias}\n{cliente}", proprias):
        problemas.append(Problema("identificador", IDENTIFICADOR.format(", ".join(fora))))
    return problemas


def conferir_rascunho(blocos: Sequence[str], briefing: Briefing, padroes: str) -> list[Problema]:
    idioma_do_cliente = "pt" if briefing.idioma == "pt" else "en"
    problemas = conferir_formato(blocos, idioma_do_cliente)
    if len(blocos) != 2:
        return problemas
    problemas += conferir_fatos("\n\n".join(blocos), briefing, padroes)
    if briefing.produto is None and any(map(ESPECIALISTA.search, blocos)):
        problemas.append(Problema("formato", SEM_PRODUTO))
    valores = valores_do_caso(briefing, padroes)
    canais, idiomas = (briefing.canal, Canal.EMAIL), ORDEM[idioma_do_cliente]
    for bloco, canal, idioma in zip(blocos, canais, idiomas, strict=True):
        problemas += conferir_oferta_do_texto(bloco, briefing, valores)
        if tortos := valores_mal_formatados(bloco, idioma):
            problemas.append(
                Problema("formato", f"Formato de valor errado em {idioma}: {', '.join(tortos)}.")
            )
        checagem = checar_resposta(EntradaChecagem(texto=bloco, canal=canal), valores.conhecidos)
        problemas += [Problema("checagem", detalhe) for detalhe in checagem.problemas]
    return list(dict.fromkeys(problemas))
