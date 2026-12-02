import json
from collections.abc import Mapping, Sequence
from typing import Any

from athena.ferramentas.registro import ErroEntrada, Ferramenta
from athena.lake import esquema
from athena.lake.executor import ExecutorAthena, FalhaLake, Linha
from athena.lake.sql_leitura import SqlRecusado
from athena.lake.travas import FILTRO, LINHAS_MAXIMO, LINHAS_PADRAO, validar

PRAZO = 60.0
MAX_CARACTERES = 30_000
LIMITE = MAX_CARACTERES + 6_000
CAMINHO = [esquema.CATALOGO, esquema.BANCO, esquema.TABELA]
COMENTARIO = (
    "Pedidos e transações de todas as plataformas. Cada linha é um item cobrado: principal, "
    "upsell, downsell, bump ou renovação."
)
COBERTURA = (
    "Não há telefone, nome, e-mail em claro, rastreio, estorno nem status nesta tabela. A carga é "
    "diária e nem toda plataforma está em dia: não encontrar aqui não prova que não existe."
)
NOTA = f"Filtro obrigatório: {FILTRO}. {COBERTURA}"
HORARIOS = (
    "Datas e horas em UTC. Para Brasília, use dt_transacao_utc AT TIME ZONE 'America/Sao_Paulo'."
)
VAZIO = (
    "Nenhum resultado com esse filtro. Isso não prova que não existe: confira o código, o período, "
    "o OFFSET e se algum valor do filtro pode ser nulo."
)
CORTE_INTERNO = "Há LIMIT ou OFFSET dentro da consulta: o resultado pode ser só uma parte."
DESCRICAO_DE_CONSULTAR = (
    "Executa UMA consulta SQL de leitura que você escreve, no dialeto do Amazon Athena (Trino): um "
    f"SELECT ou WITH só na {esquema.NOME_COMPLETO}. Obrigatório: {FILTRO}; sem ele a consulta é "
    "recusada. Filtre também cd_gateway quando souber a plataforma. Antes, confirme os nomes com "
    "banco_colunas. Agregação, agrupamento, janela e OFFSET só com o código exato do cliente ou do "
    "pedido. Colunas de custo, lucro e segredo não existem para a consulta. Devolve { columns, "
    "rows (listas de valores em texto), rowCount, limite, truncated }. Recusa volta com o motivo: "
    "corrija e tente de novo."
)


def banco_tabelas(_: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "total_legiveis": 1,
        "encontradas": 1,
        "mostrando": 1,
        "schemas": {esquema.BANCO: [{"nome": esquema.TABELA, "comentario": COMENTARIO}]},
        "notas": [NOTA],
    }


def banco_colunas(argumentos: Mapping[str, Any]) -> dict[str, Any]:
    pedida = str(argumentos.get("tabela") or "").lower()
    partes = [parte.strip(" \"'`") for parte in pedida.split(".")]
    if partes != CAMINHO[-len(partes) :]:
        raise ErroEntrada(f"Tabela não encontrada. A única é {esquema.NOME_COMPLETO}.")
    return {
        "tabela": esquema.NOME_COMPLETO,
        "tipo": "tabela",
        "comentario": COMENTARIO,
        "colunas": [
            {"nome": nome, "tipo": coluna.tipo, "comentario": coluna.descricao}
            for nome, coluna in esquema.COLUNAS.items()
        ],
        "particoes": list(esquema.PARTICOES),
        "nota": NOTA,
    }


def banco_consultar(argumentos: Mapping[str, Any], lake: ExecutorAthena) -> dict[str, Any]:
    try:
        consulta = validar(argumentos.get("sql"), argumentos.get("limite"))
        lidas = lake.executar(consulta.sql, [], consulta.limite + 1, PRAZO).linhas
    except SqlRecusado as recusa:
        raise ErroEntrada(str(recusa)) from None
    except FalhaLake as falha:
        raise ErroEntrada(
            f"Não consegui consultar o banco: {falha}. Confira o SQL, reduza o período ou filtre "
            "cd_gateway. Se repetir, avise o analista e não invente o resultado."
        ) from None
    saida = montar(consulta.colunas, lidas, consulta.limite)
    zerada = consulta.agregada and len(lidas) == 1 and set(lidas[0].values()) <= {None, "0"}
    extras = [CORTE_INTERNO] * consulta.corte_interno + [VAZIO] * (not lidas or zerada)
    if notas := [*filter(None, [saida.get("nota")]), *extras]:
        saida["nota"] = " ".join(notas)
    return saida | {"limite": consulta.limite, "horarios": HORARIOS}


def montar(colunas: Sequence[str], lidas: Sequence[Linha], limite: int) -> dict[str, Any]:
    linhas: list[list[str | None]] = []
    usado, notas, pedidas = tamanho(colunas), [], lidas[:limite]
    for lida in pedidas:
        linha = list(lida.values())
        usado += tamanho(linha)
        if usado > MAX_CARACTERES:
            notas = [
                f"Resultado cortado por tamanho em {len(linhas)} linhas: "
                "selecione menos colunas ou menos linhas."
            ]
            break
        linhas.append(linha)
    if len(lidas) > limite:
        notas.insert(0, f"Há mais linhas do que o limite de {limite}: vieram só as primeiras.")
    return {
        "columns": list(colunas),
        "rows": linhas,
        "rowCount": len(linhas),
        "truncated": bool(notas),
        **({"nota": " ".join(notas)} if notas else {}),
    }


def tamanho(valores: Sequence[str | None]) -> int:
    return len(json.dumps(valores, ensure_ascii=False)) + 1


def ferramentas_do_banco(lake: ExecutorAthena) -> list[Ferramenta]:
    return [
        Ferramenta(
            "banco_tabelas",
            "Lista as tabelas que você pode consultar no banco de pedidos (o lake da GEX).",
            {},
            banco_tabelas,
        ),
        Ferramenta(
            "banco_colunas",
            "Mostra as colunas de uma tabela: nome, tipo, comentário e o filtro obrigatório. Use "
            "antes de escrever um SELECT, para não adivinhar nomes.",
            {"tabela": {"type": "string", "description": "Nome da tabela, com ou sem o banco."}},
            banco_colunas,
            ("tabela",),
        ),
        Ferramenta(
            "banco_consultar",
            DESCRICAO_DE_CONSULTAR,
            {
                "sql": {
                    "type": "string",
                    "description": "Um SELECT ou WITH, sem parâmetros: valores direto no SQL.",
                },
                "limite": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": LINHAS_MAXIMO,
                    "description": f"Linhas (padrão {LINHAS_PADRAO}, até {LINHAS_MAXIMO}).",
                },
            },
            lambda argumentos: banco_consultar(argumentos, lake),
            ("sql",),
            LIMITE,
        ),
    ]
