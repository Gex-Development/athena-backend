from collections.abc import Sequence
from datetime import datetime

from athena.ferramentas.contratos import EntradaBuscaPedido, PedidoEncontrado, SaidaBuscaPedido
from athena.ferramentas.conversa import mensagens_em_ordem
from athena.ia.openrouter import custo_informado
from athena.identificacao.escolha import escolher_codigo
from athena.identificacao.identificar import (
    Conversa,
    Extrair,
    Identificacao,
    Perguntar,
    Vinculo,
    identificar,
)
from athena.identificacao.pedidos import FontePedidos, Grupo
from athena.identificacao.resolucao import Contato
from athena.sensor.estado import Msg


def sem_vinculo(_: Grupo) -> Vinculo:
    return Vinculo(prob=0.0, custo_usd=0.0)


def conversa_da_busca(entrada: EntradaBuscaPedido, agora: datetime) -> Conversa:
    do_cliente = [fala.em_utc for fala in entrada.falas if fala.autor == "cliente"]
    return Conversa(
        mensagens=mensagens_em_ordem(entrada.falas),
        primeira_mensagem=min(do_cliente, default=agora),
        contatos=[Contato(entrada.email, entrada.telefone)],
        codigos_do_campo=[entrada.codigo] if entrada.codigo else [],
    )


def saida_da_busca(
    identificacao: Identificacao, campo: str | None, mensagens: Sequence[Msg]
) -> SaidaBuscaPedido:
    pedidos = [
        PedidoEncontrado(
            codigo=codigo,
            codigo_incerto=incerto,
            codigos_do_grupo=list(pedido.grupo.codigos),
            grupo=pedido.grupo.id_grupo,
            plataforma=pedido.grupo.gateway,
            produto=pedido.grupo.produto,
            comprado_em=pedido.grupo.comprado_em,
            fora_da_garantia=pedido.fora_da_garantia,
            como_achou=pedido.como_achou,
            do_cliente=pedido.do_cliente,
        )
        for pedido in identificacao.pedidos
        for codigo, incerto in [escolher_codigo(pedido.grupo, campo, mensagens)]
    ]
    uso = identificacao.uso
    return SaidaBuscaPedido(
        status=identificacao.status,
        pedidos=pedidos,
        consultas=identificacao.consultas,
        custo_extracao_usd=custo_informado({"cost": uso.custo_usd}) if uso else 0.0,
    )


def procurar(
    entrada: EntradaBuscaPedido,
    fonte: FontePedidos,
    agora: datetime,
    perguntar: Perguntar = sem_vinculo,
    extrair: Extrair | None = None,
) -> tuple[SaidaBuscaPedido, Identificacao, Conversa]:
    conversa = conversa_da_busca(entrada, agora)
    identificacao = identificar(conversa, fonte, perguntar, extrair)
    saida = saida_da_busca(identificacao, entrada.codigo, conversa.mensagens)
    return saida, identificacao, conversa


def lake_buscar_pedido(
    entrada: EntradaBuscaPedido,
    fonte: FontePedidos,
    agora: datetime,
    perguntar: Perguntar = sem_vinculo,
    extrair: Extrair | None = None,
) -> SaidaBuscaPedido:
    return procurar(entrada, fonte, agora, perguntar, extrair)[0]
