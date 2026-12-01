import json
from collections.abc import Mapping
from typing import Any

from athena.ferramentas.externo import NOTA
from athena.ferramentas.planilhas.acervo import Acervo, Saida, segura, texto
from athena.ferramentas.registro import Ferramenta
from athena.planilhas.grade import Aba

TETO_COM_COLUNAS = 16_000
MAX_COLUNAS = 40
MAX_NOME = 40
DESCRICAO = (
    "Lista as planilhas da base de conhecimento (Google Sheets) que a Athena pode ler e todas as "
    "abas de cada uma, com os nomes das colunas e quantas linhas cada aba tem. Use para saber onde "
    "procurar antes de buscar ou ler."
)
PLANILHA = {
    "type": "string",
    "description": "Opcional: nome de uma planilha, para listar só as abas dela.",
}


def colunas_da_aba(aba: Aba) -> Saida:
    nomes = [n if len(n) <= MAX_NOME else f"{n[:MAX_NOME]}…" for n in aba.cabecalho[:MAX_COLUNAS]]
    sobra = len(aba.cabecalho) - len(nomes)
    return {"colunas": nomes} | ({"maisColunas": sobra} if sobra else {})


def planilha_listar(acervo: Acervo, argumentos: Mapping[str, Any]) -> Saida:
    planilhas, usado = [], 0
    for lida in acervo.ler(texto(argumentos, "planilha")):
        if lida.erro:
            planilhas.append({"planilha": lida.nome, "erro": lida.erro})
            continue
        abas: list[Saida] = []
        for aba in lida.abas:
            colunas = colunas_da_aba(aba) if usado <= TETO_COM_COLUNAS else {}
            resumo = {"aba": aba.folha.titulo} | colunas | {"linhas": len(aba.dados)}
            abas.append(resumo | ({"temMaisLinhas": True} if aba.tem_mais else {}))
            usado += len(json.dumps(abas[-1], ensure_ascii=False))
        planilhas.append({"planilha": lida.nome, "abas": abas})
    total = sum(len(planilha.get("abas", [])) for planilha in planilhas)
    return {"planilhas": planilhas, "abas": total, "nota": NOTA}


def ferramenta(acervo: Acervo) -> Ferramenta:
    return Ferramenta(
        "planilha_listar",
        DESCRICAO,
        {"planilha": PLANILHA},
        segura(lambda argumentos: planilha_listar(acervo, argumentos)),
        limite=20_000,
    )
