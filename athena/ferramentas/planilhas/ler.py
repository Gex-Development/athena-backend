import json
import re
from collections.abc import Mapping
from typing import Any

from athena.ferramentas.externo import NOTA, dobrar
from athena.ferramentas.planilhas.acervo import Acervo, Saida, segura, texto
from athena.ferramentas.planilhas.linhas import linha_mostrada
from athena.ferramentas.registro import ErroEntrada, Ferramenta
from athena.planilhas.grade import Aba, letra_da_coluna

PADRAO, MAX_LINHAS = 50, 200
MAX_VALOR_LIDO = 1_500
TETO_DO_RESULTADO = 22_000
MENOR_PEDACO, MAX_NOME = 3, 60
INTERVALO = re.compile(r"([0-9]{1,7})(?:\s*(?:-|:|a|ate)\s*([0-9]{1,7}))?")
DESCRICAO = (
    "Lê uma aba de uma planilha da base de conhecimento: as linhas de um intervalo, com o nome das "
    "colunas e os links das células. Use depois de planilha_listar ou planilha_buscar, para ver a "
    'aba inteira ou as linhas vizinhas. Sem "linhas", lê as 50 primeiras; no máximo 200 por '
    "chamada."
)
PROPRIEDADES = {
    "planilha": {
        "type": "string",
        "description": "Nome da planilha (pode omitir se só houver uma ligada).",
    },
    "aba": {
        "type": "string",
        "description": "Nome da aba (pode omitir se a planilha só tiver uma aba).",
    },
    "linhas": {
        "type": "string",
        "description": (
            'Opcional: intervalo de linhas, como "2-60" ou "120" (números da própria planilha).'
        ),
    },
    "colunas": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Opcional: só estas colunas (nomes do cabeçalho).",
    },
}


def intervalo(pedido: str) -> tuple[int, int]:
    if not pedido:
        return 1, PADRAO
    achado = INTERVALO.fullmatch(dobrar(pedido))
    de = int(achado[1]) if achado else 0
    ate = int(achado[2] or de) if achado else 0
    if not 0 < de <= ate:
        raise ErroEntrada('Não entendi "linhas": use, por exemplo, "2-60" ou "120".')
    return de, min(ate, de + MAX_LINHAS - 1)


def coluna_chamada(aba: Aba, pedida: str) -> int | None:
    procurada = " ".join(dobrar(pedida).split())
    titulos = [dobrar(titulo) for titulo in aba.cabecalho]
    letras = [letra_da_coluna(coluna).lower() for coluna in range(aba.folha.colunas)]
    for nomes in (titulos, letras):
        if procurada in nomes:
            return nomes.index(procurada)
    contidas = [i for i, titulo in enumerate(titulos) if procurada in titulo]
    return contidas[0] if contidas and len(procurada) >= MENOR_PEDACO else None


def colunas_pedidas(aba: Aba, pedidas: Any) -> set[int] | None:
    filtra = isinstance(pedidas, list) and aba.cabecalho
    nomes = [str(pedida) for pedida in pedidas] if filtra else []
    achadas = {nome: coluna_chamada(aba, nome) for nome in nomes}
    ausentes = [nome[:MAX_NOME] for nome, coluna in achadas.items() if coluna is None]
    if ausentes:
        faltam, existem = ", ".join(ausentes), "; ".join(aba.cabecalho)
        raise ErroEntrada(f"Coluna não encontrada: {faltam}. Colunas da aba: {existem}.")
    return {coluna for coluna in achadas.values() if coluna is not None} or None


def continuar(proxima: int, motivo: str) -> str:
    return f'{motivo} Para continuar: linhas "{proxima}-{proxima + PADRAO - 1}".'


def mostrar(aba: Aba, de: int, ate: int, colunas: set[int] | None) -> Saida:
    linhas: list[Saida] = []
    usado = 0
    for linha in (linha for linha in aba.dados if de <= linha.numero <= ate):
        mostrada = linha_mostrada(aba, linha, MAX_VALOR_LIDO, colunas)
        usado += len(json.dumps(mostrada, ensure_ascii=False))
        if linhas and usado > TETO_DO_RESULTADO:
            mais = continuar(linha.numero, "Há mais linhas.")
            cortado = {"cortadoNaLinha": linha.numero, "temMais": mais}
            return {"linhas": linhas, "rowCount": len(linhas)} | cortado
        linhas.append(mostrada)
    saida = {"linhas": linhas, "rowCount": len(linhas)}
    ultima = max((linha.numero for linha in aba.dados), default=0)
    if ultima > ate:
        return saida | {"temMais": continuar(ate + 1, "Há mais linhas.")}
    if aba.tem_mais:
        motivo = "Pode haver mais linhas adiante (não li o resto da aba)."
        return saida | {"temMais": continuar(aba.lida_ate + 1, motivo)}
    if linhas:
        return saida
    lida = f"Sem dados nesse intervalo (a última linha com dados lida é a {ultima})."
    return saida | {"aviso": lida if ultima else "A aba está vazia nesse intervalo."}


def planilha_ler(acervo: Acervo, argumentos: Mapping[str, Any]) -> Saida:
    de, ate = intervalo(texto(argumentos, "linhas"))
    planilha, pedida = texto(argumentos, "planilha"), texto(argumentos, "aba")
    nome, aba = acervo.ler_aba(planilha, pedida, de, ate)
    colunas = colunas_pedidas(aba, argumentos.get("colunas"))
    onde = {
        "planilha": nome,
        "aba": aba.folha.titulo,
        "colunas": aba.cabecalho,
        "linhaDoCabecalho": aba.linha_do_cabecalho or None,
        "intervalo": f"{de}-{ate}",
    }
    return onde | mostrar(aba, de, ate, colunas) | {"nota": NOTA}


def ferramenta(acervo: Acervo) -> Ferramenta:
    return Ferramenta(
        "planilha_ler",
        DESCRICAO,
        PROPRIEDADES,
        segura(lambda argumentos: planilha_ler(acervo, argumentos)),
        limite=30_000,
    )
