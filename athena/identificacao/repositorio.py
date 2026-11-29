from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Engine, text
from sqlalchemy.exc import DataError, IntegrityError

from athena.identificacao.identificar import Identificacao
from athena.identificacao.resolucao import ComoAchou

TRAVAR = text("SELECT pg_advisory_xact_lock(hashtextextended(:trava, 0))")
APAGAR = text(
    "DELETE FROM athena.pedidos_conversa "
    "WHERE conversa_id = :conversa_id AND como_achou <> 'corrigido' AND (gateway, id_grupo) "
    "NOT IN (SELECT * FROM unnest(CAST(:gateways AS text[]), CAST(:ids AS text[])))"
)
GRAVAR = text(
    "INSERT INTO athena.pedidos_conversa AS atual "
    "(conversa_id, gateway, id_grupo, como_achou, regra, prob_vinculo, fora_da_garantia) VALUES "
    "(:conversa_id, :gateway, :id_grupo, :como_achou, :regra, :prob_vinculo, :fora_da_garantia) "
    "ON CONFLICT (conversa_id, gateway, id_grupo) DO UPDATE "
    "SET como_achou = EXCLUDED.como_achou, regra = EXCLUDED.regra, gravado_em = now(), "
    "prob_vinculo = EXCLUDED.prob_vinculo, fora_da_garantia = EXCLUDED.fora_da_garantia "
    "WHERE atual.como_achou <> 'corrigido'"
)
LER = text(
    "SELECT gateway, id_grupo, como_achou, regra, prob_vinculo, fora_da_garantia "
    "FROM athena.pedidos_conversa WHERE conversa_id = :conversa_id ORDER BY gateway, id_grupo"
)
RECUSADO = (DataError, IntegrityError, UnicodeEncodeError)


class PedidosRecusados(Exception):
    pass


@dataclass(frozen=True)
class PedidoGravado:
    gateway: str
    id_grupo: str = field(repr=False)
    como_achou: ComoAchou | Literal["corrigido", "outra_conversa"]
    regra: str
    prob_vinculo: float | None
    fora_da_garantia: bool


def gravar_pedidos(engine: Engine, conversa_id: int, identificacao: Identificacao) -> None:
    grupos = [pedido.grupo for pedido in identificacao.pedidos]
    ficam = {"gateways": [g.gateway for g in grupos], "ids": [g.id_grupo for g in grupos]}
    linhas = [
        {"conversa_id": conversa_id, "gateway": g.gateway, "id_grupo": g.id_grupo, **vars(pedido)}
        for g, pedido in zip(grupos, identificacao.pedidos, strict=True)
    ]
    try:
        with engine.begin() as conexao:
            conexao.execute(TRAVAR, {"trava": f"pedidos_conversa:{conversa_id}"})
            conexao.execute(APAGAR, {"conversa_id": conversa_id, **ficam})
            if linhas:
                conexao.execute(GRAVAR, linhas)
    except RECUSADO as falha:
        origem = getattr(falha, "orig", falha)
        diag = getattr(origem, "diag", None)
        motivo = getattr(diag, "constraint_name", None) or type(origem).__name__
        raise PedidosRecusados(f"o banco recusou os pedidos da conversa: {motivo}") from None


def pedidos_da_conversa(engine: Engine, conversa_id: int) -> list[PedidoGravado]:
    with engine.connect() as conexao:
        linhas = conexao.execute(LER, {"conversa_id": conversa_id}).mappings()
        return [PedidoGravado(**linha) for linha in linhas]
