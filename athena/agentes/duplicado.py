import hashlib
from datetime import timedelta

from sqlalchemy import Engine, text

from athena.agentes.modelos import Entrada
from athena.config.settings import Settings
from athena.eventos.registro import TipoEvento, registrar
from athena.ferramentas.chatwoot.avisos import TITULO
from athena.ferramentas.contratos import EntradaGravacao

JANELA_DO_DUPLICADO = timedelta(hours=24)
ETIQUETA_DE_DUPLICADO = "duplicado"
PRIORIDADE_DA_RAJADA = "P0"
SEM_DIGITO = str.maketrans("0123456789", "ghijklmnop")
BARRADA = (
    "EXISTS (SELECT 1 FROM athena.eventos barrada WHERE barrada.conversa_id = {dona}"
    " AND barrada.dados->>'assinatura' = :assinatura AND barrada.dados->>'motivo' IS NOT NULL)"
)
ORIGINAL = text(
    "SELECT min(outra.conversa_id) FROM athena.eventos outra"
    " WHERE outra.dados->>'contato' = :contato AND outra.dados->>'assinatura' = :assinatura"
    " AND outra.dados->>'motivo' IS NULL AND outra.conversa_id <> :conversa"
    f" AND outra.em_utc >= :inicio AND NOT {BARRADA.format(dona='outra.conversa_id')}"
    " AND NOT EXISTS (SELECT 1 FROM athena.eventos propria WHERE propria.conversa_id = :conversa"
    " AND propria.dados->>'assinatura' = :assinatura AND propria.dados->>'motivo' IS NULL"
    f" AND NOT {BARRADA.format(dona=':conversa')})"
)
TRAVAR_CONTATO = text("SELECT pg_advisory_xact_lock(hashtextextended('guarda:' || :contato, 0))")
RESERVA = {"passo": "entrada", "acao": "assinatura"}
DUPLICADA = (
    "**🔁 Conversa duplicada**\n"
    "- o mesmo contato abriu outra conversa com o mesmo assunto e a mesma primeira mensagem"
    " nas últimas 24 horas\n"
    "- a Athena não classificou esta conversa; o atendimento segue na conversa original\n"
    "- **Conversa original:** {link}"
)
RAJADA = (
    "**🚨 Contato em rajada**\n"
    "- abriu conversas acima do limite\n"
    "- a Athena não classificou esta conversa nem sugeriu resposta\n"
    "- **Prioridade:** máxima, para uma pessoa"
)


def assinar(assunto: object, primeira: str) -> str | None:
    partes = [" ".join(str(parte or "").split()).casefold() for parte in (assunto, primeira)]
    if not partes[1]:
        return None
    resumo = hashlib.sha256("\n".join(partes).encode(errors="surrogatepass")).hexdigest()
    return resumo.translate(SEM_DIGITO)


def conversa_original(engine: Engine, entrada: Entrada) -> int | None:
    atual = entrada.mensagem
    parametros = {
        "contato": str(atual.contato_id),
        "assinatura": entrada.assinatura,
        "conversa": atual.conversa_id,
        "inicio": atual.recebida_em - JANELA_DO_DUPLICADO,
    }
    with engine.begin() as conexao:
        conexao.execute(TRAVAR_CONTATO, parametros)
        original = conexao.execute(ORIGINAL, parametros).scalar_one()
        if original is None:
            marca = {"contato": parametros["contato"], "assinatura": entrada.assinatura}
            registrar(conexao, atual.conversa_id, TipoEvento.PASSO, dados=RESERVA | marca)
        return original


def link_da_conversa(settings: Settings, conversa_id: int) -> str:
    base = (settings.chatwoot_api_url or "").rstrip("/")
    return f"{base}/app/accounts/{settings.chatwoot_conta}/conversations/{conversa_id}"


def aviso_da_barrada(entrada: Entrada, link: str | None, em_rajada: bool) -> EntradaGravacao:
    blocos = [TITULO, DUPLICADA.format(link=link)] if link else [TITULO]
    blocos += [RAJADA] if em_rajada else []
    return EntradaGravacao(
        conversa_id=entrada.mensagem.conversa_id,
        mensagem_id=entrada.mensagem_id,
        atributos={"ia_prioridade": PRIORIDADE_DA_RAJADA} if em_rajada else {},
        etiquetas=[ETIQUETA_DE_DUPLICADO] if link else [],
        nota_privada="\n\n".join(blocos),
        resolver=bool(link),
    )
