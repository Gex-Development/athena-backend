import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Engine
from starlette.requests import ClientDisconnect

from athena.api.auth import erro
from athena.api.entrada import (
    ConversaAlterada,
    MensagemRecebida,
    aceitar,
    aceitar_troca_de_time,
    assinatura_valida,
    instante_valido,
    token_valido,
)
from athena.config.banco import get_engine
from athena.config.settings import Settings, get_settings
from athena.eventos.registro import TipoEvento, registrar
from athena.fila import enfileirar, reclassificar
from athena.sensor.catalogo import VERSAO_CATALOGO

router = APIRouter(prefix="/v1/webhooks")

MAIOR_CORPO = 1024 * 1024


async def ler_corpo(pedido: Request) -> bytes:
    corpo = bytearray()
    async for parte in pedido.stream():
        corpo += parte
        if len(corpo) > MAIOR_CORPO:
            raise erro(413, "Corpo maior que 1 MiB.", "payload_too_large")
    return bytes(corpo)


async def corpo_assinado(pedido: Request, segredo: str | None) -> bytes:
    instante = pedido.headers.get("X-Chatwoot-Timestamp", "")
    assinatura = pedido.headers.get("X-Chatwoot-Signature", "")
    recusa = erro(401, "Assinatura inválida.", "unauthorized")
    segredo = (segredo or "").strip()
    if not segredo or not instante_valido(instante, time.time()):
        raise recusa
    try:
        corpo = await ler_corpo(pedido)
    except ClientDisconnect:
        raise recusa from None
    if not assinatura_valida(segredo, assinatura, instante, corpo):
        raise recusa
    return corpo


async def corpo_com_token(pedido: Request, token: str | None, cabecalho: str) -> bytes:
    recusa = erro(401, "Token inválido.", "unauthorized")
    if not token_valido((token or "").strip(), cabecalho):
        raise recusa
    try:
        return await ler_corpo(pedido)
    except ClientDisconnect:
        raise recusa from None


def receber(engine: Engine, mensagem: MensagemRecebida) -> None:
    inicio = time.monotonic()
    conversa, caixa = mensagem.conversation.id, mensagem.inbox.id
    with engine.begin() as conexao:
        item = enfileirar(conexao, mensagem_id=mensagem.id, conversa_id=conversa, caixa_id=caixa)
        if item is not None:
            dados = {"fila": item, "caixa": caixa}
            registrar(
                conexao,
                conversa,
                TipoEvento.RECEBIDA,
                versao_catalogo=VERSAO_CATALOGO,
                duracao_ms=round((time.monotonic() - inicio) * 1000),
                dados=dados,
            )


def reabrir(engine: Engine, conversa: ConversaAlterada) -> None:
    ids = {"conversa_id": conversa.id, "caixa_id": conversa.inbox_id}
    with engine.begin() as conexao:
        reclassificar(conexao, **ids, time=conversa.time_novo, anterior=conversa.time_anterior)


@router.post("/chatwoot")
async def chatwoot(
    pedido: Request,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    cabecalho = pedido.headers.get("Authorization")
    if cabecalho is None:
        corpo = await corpo_assinado(pedido, settings.chatwoot_webhook_secret)
    else:
        corpo = await corpo_com_token(pedido, settings.webhook_token_interno, cabecalho)
    conta, caixas = settings.chatwoot_conta, settings.caixas_de_atendimento
    if mensagem := aceitar(corpo, conta, caixas):
        await run_in_threadpool(receber, engine, mensagem)
    elif conversa := aceitar_troca_de_time(corpo, conta, caixas):
        await run_in_threadpool(reabrir, engine, conversa)
    return {"status": "ok"}
