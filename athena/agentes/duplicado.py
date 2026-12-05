from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import timedelta

from athena.agentes.modelos import Entrada
from athena.agentes.regras import Caso
from athena.config.settings import Settings
from athena.ferramentas.chatwoot.avisos import ATENCAO, TITULO
from athena.ferramentas.chatwoot.modelos import Conversa
from athena.ferramentas.contratos import EntradaGravacao, Prioridade

JANELA_DO_DUPLICADO = timedelta(hours=24)
ETIQUETA_DE_DUPLICADO = "duplicado"
PRIORIDADE_DA_RAJADA = "P0"
RESOLVIDA = "resolved"
DUPLICADA = (
    "**🔁 Conversa duplicada**\n"
    "- o mesmo contato já tem outra conversa aberta ou aberta nas últimas 24 horas\n"
    "- **Conversa original:** {link}"
)
RAJADA = (
    "**🚨 Contato em rajada**\n"
    "- abriu conversas acima do limite\n"
    "- **Prioridade:** P0{onde}, para uma pessoa"
)
NA_ORIGINAL = " na conversa original"
SEM_RESPOSTA = f"{ATENCAO}\n- a Athena não classificou esta conversa nem sugeriu resposta"


def conversa_original(conversa: Conversa, do_contato: Iterable[Conversa]) -> int | None:
    criada = conversa.criada_em
    if criada is None:
        return None
    candidatas = [
        (outra.criada_em, outra.numero)
        for outra in do_contato
        if outra.criada_em is not None
        and (outra.criada_em, outra.numero) < (criada, conversa.numero)
        and (outra.status != RESOLVIDA or outra.criada_em >= criada - JANELA_DO_DUPLICADO)
    ]
    return min(candidatas)[1] if candidatas else None


def link_da_conversa(settings: Settings, conversa_id: int) -> str:
    base = (settings.chatwoot_api_url or "").rstrip("/")
    return f"{base}/app/accounts/{settings.chatwoot_conta}/conversations/{conversa_id}"


def aviso_da_barrada(
    entrada: Entrada, link: str | None, em_rajada: bool, na_original: bool = False
) -> EntradaGravacao:
    blocos = [TITULO, DUPLICADA.format(link=link)] if link else [TITULO]
    blocos += [RAJADA.format(onde=NA_ORIGINAL if na_original else "")] if em_rajada else []
    return EntradaGravacao(
        conversa_id=entrada.mensagem.conversa_id,
        mensagem_id=entrada.mensagem_id,
        atributos={"ia_prioridade": PRIORIDADE_DA_RAJADA} if em_rajada and not na_original else {},
        etiquetas=[ETIQUETA_DE_DUPLICADO] if link else [],
        nota_privada="\n\n".join([*blocos, SEM_RESPOSTA]),
        resolver=bool(link),
    )


def prioridade_da_original(conversa_id: int) -> EntradaGravacao:
    atributos = {"ia_prioridade": PRIORIDADE_DA_RAJADA}
    return EntradaGravacao(conversa_id=conversa_id, atributos=atributos, leitura=atributos)


def com_o_p0_mantido(caso: Caso, lidos: Mapping[str, str]) -> Caso:
    risco = caso.avaliacao.risco
    if lidos.get("ia_prioridade") != PRIORIDADE_DA_RAJADA or risco.prioridade == Prioridade.P0:
        return caso
    mantido = risco.model_copy(update={"prioridade": Prioridade.P0})
    return replace(caso, avaliacao=caso.avaliacao.model_copy(update={"risco": mantido}))
