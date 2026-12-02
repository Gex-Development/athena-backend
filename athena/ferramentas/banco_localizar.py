from collections.abc import Mapping
from typing import Any

from athena.ferramentas.banco import COBERTURA, HORARIOS, LIMITE, PRAZO, montar
from athena.ferramentas.registro import ErroEntrada, Ferramenta
from athena.identificacao.chaves import hash_do_email
from athena.identificacao.janela import normalizar_codigo
from athena.lake import esquema
from athena.lake.executor import ExecutorAthena, FalhaLake, Linha

DIAS = 400
MAX_VALORES = 10
MAX_CARACTERES = 120
LINHAS_POR_VALOR = 20
CODIGOS = ("id_transacao_gateway", "id_transacao", "id_grupo_pedido")
COLUNAS = (
    *("cd_gateway", "dt_transacao_utc", *CODIGOS, "id_cliente", "nm_produto", "cd_tipo_item"),
    *("qt_unidades", "vl_coletado_usd", "fl_recorrente", "fl_teste"),
)
NAO_NEGUE = "NÃO diga ao analista que não existe"
DICA = "Para mais colunas, use banco_consultar com o código ou o id_cliente encontrado."
DICA_VAZIA = (
    f"nada encontrado nos últimos {DIAS} dias. {COBERTURA} Diga que não encontrou nesta base, cite "
    "o valor e peça para conferir o número e a plataforma. Não deduza nem invente."
)
DESCRICAO = (
    f"Procura um valor exato (código do pedido, transação, e-mail ou id) na "
    f"{esquema.NOME_COMPLETO}, nos últimos {DIAS} dias, e devolve as linhas encontradas. Use "
    "SEMPRE que o analista der um identificador, sem precisar saber a plataforma. Vários valores: "
    f"UMA chamada com valores (até {MAX_VALORES}). O final de renovação do código (como -B001) não "
    "conta. Não procura telefone, nome nem rastreio."
)


def chave_de(valor: str) -> str:
    return (hash_do_email(valor) or "") if "@" in valor else normalizar_codigo(valor)


def valores_de(argumentos: Mapping[str, Any]) -> list[str]:
    varios = argumentos.get("valores")
    lidos = [argumentos.get("valor"), *(varios if isinstance(varios, list) else [])]
    textos = [str(lido).strip() for lido in lidos if lido is not None]
    valores = list(dict.fromkeys(filter(None, textos)))
    if not valores:
        raise ErroEntrada('Informe "valor" (um) ou "valores" (vários).')
    if len(valores) > MAX_VALORES:
        raise ErroEntrada(f"Até {MAX_VALORES} valores por chamada.")
    if any(len(valor) > MAX_CARACTERES or not chave_de(valor) for valor in valores):
        raise ErroEntrada(f"Cada valor é um código ou e-mail de até {MAX_CARACTERES} caracteres.")
    return valores


def montar_busca(valores: list[str], limite: int) -> tuple[str, list[str]]:
    codigos = [chave_de(valor) for valor in valores if "@" not in valor]
    clientes = [chave_de(valor).lower() for valor in valores]
    filtros = [f"id_cliente IN ({marcas(clientes)})"]
    if codigos:
        filtros += [
            f"regexp_replace(upper({coluna}), '-[BL][0-9]+$', '') IN ({marcas(codigos)})"
            for coluna in CODIGOS
        ]
    sql = (
        f"SELECT {', '.join(COLUNAS)} FROM {esquema.NOME_COMPLETO} "
        f"WHERE {esquema.COLUNA_DE_DATA} >= current_date - INTERVAL '{DIAS}' DAY "
        f"AND ({' OR '.join(filtros)}) ORDER BY dt_transacao_utc DESC LIMIT {limite}"
    )
    return sql, [*clientes, *codigos * len(CODIGOS)]


def marcas(valores: list[str]) -> str:
    return ", ".join("?" * len(valores))


def onde_apareceu(linhas: list[Linha], valores: list[str]) -> dict[str, list[str]]:
    achados: dict[str, list[str]] = {}
    for valor in valores:
        procurada = chave_de(valor).upper()
        colunas = [
            coluna
            for coluna in ("id_cliente", *CODIGOS)
            if any(normalizar_codigo(linha[coluna] or "") == procurada for linha in linhas)
        ]
        if colunas:
            achados[valor] = colunas
    return achados


def banco_localizar(argumentos: Mapping[str, Any], lake: ExecutorAthena) -> dict[str, Any]:
    valores = valores_de(argumentos)
    limite = LINHAS_POR_VALOR * len(valores)
    sql, parametros = montar_busca(valores, limite + 1)
    try:
        lidas = lake.executar(sql, parametros, limite + 1, PRAZO).linhas
    except FalhaLake as falha:
        raise ErroEntrada(
            f"Busca não concluída: {falha}. {NAO_NEGUE}: diga que a busca não pôde ser concluída "
            "agora e tente de novo."
        ) from None
    tabela = montar(COLUNAS, lidas, limite)
    cortada, nota = tabela.pop("truncated"), tabela.pop("nota", "")
    achados = onde_apareceu(lidas[: tabela["rowCount"]], valores)
    faltam = [valor for valor in valores if valor not in achados]
    colunas = list(dict.fromkeys(coluna for lista in achados.values() for coluna in lista))
    dicas = [DICA] if achados else []
    if faltam and cortada:
        nota += f" Nem todos os valores couberam. {NAO_NEGUE}: procure um por vez."
    elif faltam:
        dicas.append(f"{', '.join(faltam)}: {DICA_VAZIA}")
    pedido: dict[str, Any] = {"valor": valores[0]}
    encontrado = {"tabela": esquema.NOME_COMPLETO, "colunasProcuradas": colunas}
    if len(valores) > 1:
        vistos = encontrado["valores"] = list(achados)
        pedido = {"valores": valores, "valoresEncontrados": vistos, "valoresNaoEncontrados": faltam}
    return {
        **pedido,
        "tabelasVerificadas": 1,
        "tabelasCandidatas": 1,
        "encontrados": [encontrado | tabela] if achados else [],
        "tabelas": [esquema.NOME_COMPLETO],
        **({"nota": nota} if nota else {}),
        "horarios": HORARIOS,
        "dica": " ".join(dicas),
    }


def ferramenta_de_localizar(lake: ExecutorAthena) -> Ferramenta:
    propriedades = {
        "valor": {"type": "string", "description": "O valor exato, como o analista deu."},
        "valores": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": MAX_VALORES,
            "description": "Vários valores exatos. Informe valor ou valores.",
        },
    }
    return Ferramenta(
        "banco_localizar",
        DESCRICAO,
        propriedades,
        lambda argumentos: banco_localizar(argumentos, lake),
        limite=LIMITE,
    )
