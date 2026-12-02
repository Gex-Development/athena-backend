from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from athena.identificacao.resumo import EstornoDatado, ItemVendido, Venda
from athena.lake.compras import Chave, ExecutorLake, Filtro, ler_compras, momento, unicas
from athena.lake.executor import Linha
from athena.lake.pedidos import campos_do_estorno, campos_do_item, do_dono

DATA_EXATA = {"0", "false"}


def campos_do_estorno_datado(linha: Linha) -> dict[str, Any]:
    exata = (linha["fl_data_aproximada"] or "").lower() in DATA_EXATA
    data = linha["dt_evento_utc"] if exata else None
    return {**campos_do_estorno(linha), "feito_em": momento(data)}


def venda_da(chave: Chave, linhas: Sequence[Linha]) -> Venda:
    itens, eventos = unicas(linhas, "id_transacao"), unicas(linhas, "id_evento")
    return Venda(
        gateway=chave[0],
        id_grupo=chave[1],
        itens=tuple(ItemVendido(**campos_do_item(linha)) for linha in itens),
        estornos=tuple(EstornoDatado(**campos_do_estorno_datado(linha)) for linha in eventos),
    )


@dataclass(frozen=True)
class VendasDoLake:
    lake: ExecutorLake

    def buscar(self, grupos: frozenset[Chave], clientes: frozenset[str]) -> list[Venda]:
        filtro = Filtro()
        filtro.em("id_cliente IN ({})", clientes)
        filtro.em("cd_gateway || ' ' || id_grupo_pedido IN ({})", {" ".join(g) for g in grupos})
        vendas = []
        for chave, linhas in ler_compras(self.lake, filtro).items():
            donos = clientes | {li["id_cliente"] for li in do_dono(linhas) if chave in grupos}
            if da_pessoa := [linha for linha in linhas if linha["id_cliente"] in donos]:
                vendas.append(venda_da(chave, da_pessoa))
        return vendas
