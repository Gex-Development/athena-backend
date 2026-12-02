import re
import unicodedata

from athena.identificacao.janela import normalizar_codigo
from athena.redator.briefing import Briefing, PedidoDoBriefing

EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+")
UPSELL = re.compile(r"upsell|upgrade", re.I)
NAO_PROCURADO = "Que o pedido foi procurado, encontrado ou não encontrado."
PEDIR_O_PEDIDO = " Peça ao cliente o número do pedido ou o e-mail da compra, para confirmá-lo."
SEM_PEDIDO_DA_OFERTA = (
    "de qual pedido é a oferta. Confirme o pedido que o cliente quer cancelar antes de enviar."
)
OFERTA_DE_OUTRO_PEDIDO = (
    "a oferta certa: o valor usado como base não é o do pedido que o cliente quer cancelar."
)
NAO_E_NOME = re.compile(
    r"mrs?|mister|ms|miss|mx|sra?|srta|dra?|doctor|doutora?|prof|dona|senhora?|senor(?:a|ita)?"
    r"|jr|junior|senior|filho|neto|i{2,3}|iv"
    r"|d[aeiou]|d[ao]s|del|la|las|los|le|van|von|der|den|el|al|bin|and"
)


def pedido_indicado(briefing: Briefing) -> PedidoDoBriefing | None:
    escrito = briefing.pedido_a_cancelar or ""
    citado = normalizar_codigo(escrito)
    achados = [p for p in briefing.pedidos if citado and normalizar_codigo(p.codigo) == citado]
    if len(achados) > 1:
        achados = [p for p in achados if p.codigo.casefold() == escrito.casefold()]
    return achados[0] if len(achados) == 1 else None


def pedido_da_oferta(briefing: Briefing) -> PedidoDoBriefing | None:
    if briefing.pedido_a_cancelar:
        return pedido_indicado(briefing)
    if len(briefing.pedidos) == 1:
        return briefing.pedidos[0]
    adicionais = [p for p in briefing.pedidos if UPSELL.search(p.tipo or "")]
    return adicionais[0] if len(adicionais) == 1 else None


def nomes(texto: str) -> set[str]:
    letras = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in letras if unicodedata.category(c)[0] != "M").casefold()
    palavras = re.findall(r"[^\W\d_]{2,}", EMAIL.sub(" ", sem_acento))
    return {palavra for palavra in palavras if not NAO_E_NOME.fullmatch(palavra)}


def de_outra_pessoa(briefing: Briefing) -> list[PedidoDoBriefing]:
    cliente = nomes(briefing.cliente)
    donos = [(pedido, nomes(pedido.dono or "")) for pedido in briefing.pedidos]
    return [pedido for pedido, dono in donos if cliente and dono and not cliente & dono]


def conferir_dono(briefing: Briefing) -> str | None:
    outros = de_outra_pessoa(briefing)
    if not outros:
        return None
    return (
        f"o pedido {outros[0].codigo} está no nome de outra pessoa. Confirme o pedido deste "
        "cliente (número, e-mail ou conversa) antes de enviar."
    )


def conferir_oferta(briefing: Briefing) -> str | None:
    if not briefing.oferta or not briefing.pedidos:
        return None
    pedido = pedido_da_oferta(briefing)
    if pedido is None:
        return SEM_PEDIDO_DA_OFERTA
    base = pedido.valor_sem_taxas_usd
    return None if base in (None, briefing.oferta.base_usd) else OFERTA_DE_OUTRO_PEDIDO


def pendencia(briefing: Briefing) -> str | None:
    return conferir_dono(briefing) or conferir_oferta(briefing)


def sem_o_pedido(briefing: Briefing) -> Briefing:
    de_outro = briefing.produto in {pedido.produto for pedido in de_outra_pessoa(briefing)}
    produto = {"produto": None, "ficha_do_produto": None} if de_outro else {}
    return briefing.model_copy(
        update={
            **produto,
            "objetivo": briefing.objetivo + PEDIR_O_PEDIDO,
            "pedidos": (),
            "pedido_a_cancelar": None,
            "pedido_localizado": False,
            "oferta": None,
            "nao_dizer": NAO_PROCURADO,
        }
    )
