from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from athena.identificacao.janela import normalizar_codigo
from athena.identificacao.pedidos import Chaves, Estorno, Grupo, Item
from athena.lake.compras import (
    Chave,
    ExecutorLake,
    Filtro,
    codigo_sql,
    codigos_aceitos,
    ler_compras,
    momento,
    unicas,
    valor,
)
from athena.lake.executor import Linha


def unidades(texto: str | None) -> int | None:
    lido = valor(texto)
    return int(lido) if lido is not None and lido > 0 else None


def campos_do_item(linha: Linha) -> dict[str, Any]:
    return {
        "codigo": linha["id_transacao_gateway"],
        "tipo": linha["cd_tipo_item"],
        "produto": linha["nm_produto"],
        "comprado_em": momento(linha["dt_transacao_utc"]),
        "cobrado_usd": valor(linha["vl_coletado_usd"]),
        "sem_taxas_usd": valor(linha["vl_sem_taxas_usd"]),
        "unidades": unidades(linha.get("qt_unidades")),
    }


def estornado(texto: str | None) -> Decimal | None:
    lido = valor(texto)
    return lido if lido is None or lido >= 0 else None


def campos_do_estorno(linha: Linha) -> dict[str, Any]:
    return {
        "codigo": linha["id_transacao_gateway"],
        "tipo": linha["cd_tipo_evento"],
        "valor_usd": estornado(linha["vl_evento_usd"]),
        "imposto_usd": estornado(linha["vl_evento_iva_usd"]),
    }


def do_dono(linhas: Sequence[Linha]) -> list[Linha]:
    com_cliente = [linha for linha in linhas if linha["id_cliente"]] or linhas
    fronts = [linha for linha in com_cliente if linha["cd_tipo_item"] == "front"]
    dono = (fronts or com_cliente)[0]["id_cliente"]
    return [linha for linha in linhas if linha["id_cliente"] == dono]


def grupo_da(chave: Chave, linhas: Sequence[Linha]) -> Grupo:
    itens, eventos = unicas(linhas, "id_transacao"), unicas(linhas, "id_evento")
    principal = next((li for li in itens if li["cd_tipo_item"] == "front"), itens[0])
    conta = principal["clientes_no_telefone"] if principal["telefone"] else None
    codigos = (li["id_transacao_gateway"] for li in (principal, *itens))
    return Grupo(
        gateway=chave[0],
        id_grupo=chave[1],
        id_cliente=principal["id_cliente"] or "",
        comprado_em=momento(itens[0]["dt_transacao_utc"]),
        codigos=tuple(dict.fromkeys(codigo for codigo in codigos if codigo)),
        produto=principal["nm_produto_casa"] or principal["nm_produto"],
        telefone=principal["telefone"],
        clientes_no_telefone=int(conta) if conta else None,
        itens=tuple(Item(**campos_do_item(linha)) for linha in itens),
        estornos=tuple(Estorno(**campos_do_estorno(linha)) for linha in eventos),
    )


def responde(grupo: Grupo, linhas: Sequence[Linha], chaves: Chaves) -> bool:
    so_do_dono = len({linha["id_cliente"] for linha in linhas}) == 1
    codigos = grupo.citaveis if so_do_dono else set(map(normalizar_codigo, grupo.codigos))
    tem_contato = grupo.id_cliente in chaves.clientes or grupo.telefone in chaves.telefones
    return tem_contato or not codigos.isdisjoint(chaves.codigos)


@dataclass(frozen=True)
class PedidosDoLake:
    lake: ExecutorLake

    def buscar(self, chaves: Chaves) -> list[Grupo]:
        filtro, codigos = Filtro(), codigos_aceitos(chaves.codigos)
        filtro.em("id_cliente IN ({})", chaves.clientes)
        do_telefone = "SELECT id_cliente FROM cadastro WHERE telefone IN ({})"
        filtro.em(f"id_cliente IN ({do_telefone})", chaves.telefones)
        for coluna in ("id_transacao_gateway", "id_grupo_pedido"):
            filtro.em(f"{codigo_sql(coluna)} IN ({{}})", codigos)
        achados = [
            (grupo_da(chave, do_dono(linhas)), linhas)
            for chave, linhas in ler_compras(self.lake, filtro).items()
        ]
        return [grupo for grupo, linhas in achados if responde(grupo, linhas, chaves)]
