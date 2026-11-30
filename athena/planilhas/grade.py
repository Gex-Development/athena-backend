from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import batched
from typing import Any, NamedTuple

import httpx

from athena.planilhas.google import ErroGoogle, ler_planilha
from athena.planilhas.links import MAX_CELULA, Link, links_da_celula

MAX_COLUNAS = 100
MAX_CELULAS = 100_000
ABAS_POR_PEDIDO = 6
LINHAS_DO_CABECALHO = 10
MAX_NOME_DE_COLUNA = 80
CAMPOS_DAS_ABAS = (
    "sheets(properties(sheetId,title,index,sheetType,gridProperties(rowCount,columnCount)))"
)
CAMPOS_DA_GRADE = (
    "sheets(properties(sheetId),data(startRow,rowData(values(formattedValue,hyperlink,"
    "textFormatRuns(startIndex,format(link(uri))),"
    "chipRuns(startIndex,chip(richLinkProperties(uri,mimeType)))))))"
)


@dataclass(frozen=True)
class Folha:
    id: int
    titulo: str
    linhas: int
    colunas: int

    @property
    def limite(self) -> int:
        return min(self.linhas, MAX_CELULAS // self.colunas)


class Faixa(NamedTuple):
    folha: Folha
    de: int
    ate: int

    def a1(self) -> str:
        titulo = self.folha.titulo.replace("'", "''")
        return f"'{titulo}'!A{self.de}:{letra_da_coluna(self.folha.colunas - 1)}{self.ate}"


@dataclass(frozen=True)
class Linha:
    numero: int
    valores: list[str] = field(repr=False)
    links: list[Link] = field(repr=False)


@dataclass(frozen=True)
class Aba:
    folha: Folha
    linhas: list[Linha] = field(repr=False)
    lida_ate: int
    linha_do_cabecalho: int
    cabecalho: list[str]

    @property
    def tem_mais(self) -> bool:
        return self.lida_ate < self.folha.linhas

    @property
    def dados(self) -> list[Linha]:
        return [linha for linha in self.linhas if linha.numero != self.linha_do_cabecalho]

    def nome_da_coluna(self, coluna: int) -> str:
        nomes = self.cabecalho
        return nomes[coluna] if coluna < len(nomes) else letra_da_coluna(coluna)


def letra_da_coluna(posicao: int) -> str:
    letras, resto = "", posicao + 1
    while resto > 0:
        resto, sobra = divmod(resto - 1, 26)
        letras = chr(ord("A") + sobra) + letras
    return letras


def montar_linha(numero: int, celulas: Sequence[dict[str, Any]]) -> Linha | None:
    valores = [celula.get("formattedValue", "")[:MAX_CELULA] for celula in celulas]
    links = [link for i, celula in enumerate(celulas) for link in links_da_celula(celula, i)]
    while valores and not valores[-1]:
        valores.pop()
    return Linha(numero, valores, links) if valores or links else None


def montar_aba(folha: Folha, linhas: Sequence[Linha], lida_ate: int) -> Aba:
    for linha in linhas:
        nomes = [" ".join(valor.split())[:MAX_NOME_DE_COLUNA] for valor in linha.valores]
        if linha.numero <= LINHAS_DO_CABECALHO and any(nomes):
            cabecalho = [nome or letra_da_coluna(i) for i, nome in enumerate(nomes)]
            return Aba(folha, list(linhas), lida_ate, linha.numero, cabecalho)
    return Aba(folha, list(linhas), lida_ate, 0, [])


@dataclass(frozen=True)
class Leitor:
    http: httpx.Client
    token: str = field(repr=False)

    def folhas(self, id: str) -> list[Folha]:
        dados = ler_planilha(self.http, self.token, id, [("fields", CAMPOS_DAS_ABAS)])
        propriedades = [folha["properties"] for folha in dados["sheets"]]
        grades = [p for p in propriedades if p.get("sheetType", "GRID") == "GRID"]
        return [
            Folha(
                p["sheetId"],
                p["title"],
                p["gridProperties"]["rowCount"],
                min(p["gridProperties"]["columnCount"], MAX_COLUNAS),
            )
            for p in sorted(grades, key=lambda p: p.get("index", 0))
        ]

    def abas(self, id: str, folhas: Sequence[Folha]) -> list[Aba]:
        linhas: dict[int, list[Linha]] = {}
        for lote in batched(folhas, ABAS_POR_PEDIDO, strict=False):
            linhas |= self._lote(id, [Faixa(folha, 1, folha.limite) for folha in lote])
        return [montar_aba(folha, linhas.get(folha.id, []), folha.limite) for folha in folhas]

    def janela(self, id: str, folha: Folha, de: int) -> Aba:
        ate = min(de + MAX_CELULAS // folha.colunas - 1, folha.linhas)
        faixas = [Faixa(folha, 1, LINHAS_DO_CABECALHO), Faixa(folha, de, ate)]
        return montar_aba(folha, self._linhas(id, faixas).get(folha.id, []), ate)

    def _lote(self, id: str, faixas: Sequence[Faixa]) -> dict[int, list[Linha]]:
        try:
            return self._linhas(id, faixas)
        except ErroGoogle as falha:
            if falha.motivo != "too_large" or len(faixas) == 1:
                raise
        return {n: linhas for uma in faixas for n, linhas in self._linhas(id, [uma]).items()}

    def _linhas(self, id: str, faixas: Sequence[Faixa]) -> dict[int, list[Linha]]:
        campos = [("fields", CAMPOS_DA_GRADE), ("prettyPrint", "false")]
        campos += [("ranges", faixa.a1()) for faixa in faixas]
        dados = ler_planilha(self.http, self.token, id, campos)
        achadas: dict[int, list[Linha]] = defaultdict(list)
        for folha in dados.get("sheets", []):
            for bloco in folha.get("data", []):
                for numero, linha in enumerate(bloco.get("rowData", []), bloco.get("startRow", 0)):
                    if montada := montar_linha(numero + 1, linha.get("values", [])[:MAX_COLUNAS]):
                        achadas[folha["properties"]["sheetId"]].append(montada)
        return achadas
