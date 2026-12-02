import re

from athena.conteudo.links import link_simples
from athena.conteudo.mostrar_pagina import NOTA, ORCAMENTO, Resultado, avisar, embrulhar
from athena.conteudo.pdf import Documento
from athena.conteudo.trechos import CORTE, MENOR_ESPACO, faixas_com, ocorrencias, termos_da_busca

MAX_LINKS = 80
MAX_SUMARIO = 200
CABECALHO = 16
DIGITALIZADO = (
    "Este PDF não tem texto extraível: é digitalizado (só imagem). A leitura por OCR ainda não "
    "está disponível na Athena; peça ao responsável a versão em texto ou abra o arquivo."
)
COMO_LER_MAIS = (
    'Sumário = página:caracteres. Para ler outras partes, chame de novo com "paginas" (ex.: '
    '"12-15") ou com "busca" (palavras que devem aparecer na página). Página longa cortada: '
    '"paginas" com o número dela e "posicao" com o caractere de onde continuar.'
)
INTERVALO = r"\d{1,5}(?:\s*-\s*\d{1,5})?"
PEDIDO = re.compile(rf"{INTERVALO}(?:\s*,\s*{INTERVALO})*")

Partes = dict[int, str]


def paginas_pedidas(texto: str, total: int) -> list[int] | None:
    if not PEDIDO.fullmatch(texto):
        return None
    paginas: set[int] = set()
    for parte in texto.split(","):
        pontas = [int(ponta) for ponta in parte.split("-")]
        paginas.update(range(max(1, min(pontas)), min(total, max(pontas)) + 1))
    return sorted(paginas)


def por_busca(paginas: list[str], termos: list[str], orcamento: int) -> Partes:
    notas = {n: ocorrencias(texto, termos) for n, texto in enumerate(paginas, 1)}
    batem = sorted((n for n in notas if notas[n][0]), key=lambda n: notas[n], reverse=True)
    partes: Partes = {}
    sobra = orcamento
    for n in batem:
        texto = paginas[n - 1]
        parte = f"[página {n}]\n{texto}"
        if len(texto) + CABECALHO > sobra:
            espaco = (min(sobra, orcamento // 2) if partes else sobra) - 120
            if partes and espaco < MENOR_ESPACO:
                continue
            corpo = CORTE.join(
                f"[caracteres {de + 1}–{ate}]\n{texto[de:ate]}"
                for de, ate in faixas_com(texto, termos, espaco)
            )
            parte = (
                f"[página {n}: só os trechos com a busca; a página tem {len(texto)} caracteres]\n"
                f"{corpo}"
            )
        partes[n] = parte
        sobra -= len(parte)
    return partes


def em_sequencia(
    saida: Resultado, paginas: list[str], escolhidas: list[int], inicio: int, orcamento: int
) -> Partes:
    partes: Partes = {}
    sobra = orcamento
    for n in escolhidas:
        texto = paginas[n - 1]
        total = len(texto)
        if inicio and inicio >= total:
            avisar(
                saida,
                f'"posicao" {inicio} passa do fim da página {n} (ela tem {total} caracteres): '
                "segue a página desde o começo.",
            )
            inicio = 0
        if partes and total + CABECALHO > sobra:
            break
        ate = min(total, inicio + sobra)
        faixa = f"[página {n}: caracteres {inicio + 1}–{ate} de {total}]"
        partes[n] = f"{faixa if inicio or ate < total else f'[página {n}]'}\n{texto[inicio:ate]}"
        if ate < total:
            saida["continuar"] = {"paginas": str(n), "posicao": ate}
            partes[n] += (
                f"\n[... página cortada: tem {total} caracteres; para continuar, chame de novo "
                f'com "paginas": "{n}" e "posicao": {ate}]'
            )
            break
        sobra -= ate - inicio + CABECALHO
        inicio = 0
    return partes


def avisar_da_leitura(saida: Resultado, documento: Documento) -> bool:
    lidas = len(documento.paginas)
    if documento.total > lidas:
        avisar(
            saida,
            f"PDF com {documento.total} páginas: só as primeiras {lidas} foram lidas.",
        )
    if documento.texto_cortado:
        avisar(saida, "O texto deste PDF passa do limite que a Athena guarda: o fim ficou de fora.")
    letras = [len("".join(texto.split())) for texto in documento.paginas]
    if sum(letras) < max(1, lidas * 3):
        saida |= {"somenteImagem": True, "aviso": DIGITALIZADO}
        return False
    if vazias := letras.count(0):
        avisar(
            saida,
            f"{vazias} de {lidas} páginas não têm texto extraível (são imagem; sem OCR nesta "
            "etapa).",
        )
    return True


def escolher(
    saida: Resultado, documento: Documento, busca: str, paginas: str, posicao: int, orcamento: int
) -> Partes:
    lidas, total = len(documento.paginas), documento.total
    pedidas = paginas_pedidas(paginas, lidas) if paginas else None
    if paginas and pedidas is None:
        avisar(saida, f'Não entendi "paginas" ({paginas[:40]}): use, por exemplo, "3-5" ou "2, 7".')
    if pedidas == []:
        tamanho = f"{total} página{'s' if total > 1 else ''}"
        if total > lidas:
            tamanho += f", e só as primeiras {lidas} foram lidas"
        avisar(
            saida,
            f"Não existe a página pedida ({paginas[:40]}): o PDF tem {tamanho}. Nenhuma página foi "
            "incluída.",
        )
        return {}
    if not pedidas and (termos := termos_da_busca(busca)):
        if not (partes := por_busca(documento.paginas, termos, orcamento)):
            avisar(
                saida,
                f'Nenhuma página contém "{busca[:80]}". Veja o sumário e peça as páginas por '
                "número.",
            )
        return partes
    todas = list(range(1, lidas + 1))
    return em_sequencia(saida, documento.paginas, pedidas or todas, posicao, orcamento)


def mostrar_pdf(
    documento: Documento, busca: str, paginas: str, posicao: int, orcamento: int = ORCAMENTO
) -> Resultado:
    tamanhos = [len(texto) for texto in documento.paginas]
    saida: Resultado = {
        "tipo": "pdf",
        "paginas": documento.total,
        "caracteres": sum(tamanhos),
        "nota": NOTA,
    }
    if not avisar_da_leitura(saida, documento):
        return saida
    partes = escolher(saida, documento, busca, paginas, posicao, orcamento)
    saida["paginasIncluidas"] = sorted(partes)
    if partes:
        saida["conteudo"] = embrulhar("\n\n".join(partes[n] for n in sorted(partes)))
    if paginas or busca or posicao or len(partes) < len(tamanhos) or "continuar" in saida:
        resumo = enumerate(tamanhos[:MAX_SUMARIO], 1)
        saida["sumario"] = " ".join(f"{n}:{tamanho}" for n, tamanho in resumo)
        saida["comoLerMais"] = COMO_LER_MAIS
    if documento.links:
        saida["links"] = [link_simples(url) for url in documento.links[:MAX_LINKS]]
    return saida
