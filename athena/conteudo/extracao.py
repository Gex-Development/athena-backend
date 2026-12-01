import json
import logging
import os
import subprocess
import sys
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

from athena.conteudo.leitor_html import ler_html
from athena.conteudo.pagina import LeituraFalhou, Pagina, decodificar, ler_texto_simples
from athena.conteudo.pdf import Documento, ler_pdf
from athena.guarda.busca import Baixado

PRAZO = 35.0
MAX_MEMORIA = 512 * 1024 * 1024
RAIZ = Path(__file__).resolve().parents[2]
COMANDO = (sys.executable, "-m", "athena.conteudo.extracao")
DO_SISTEMA = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG")
DEMOROU = "O conteúdo é pesado demais para a Athena ler: a leitura passou do prazo."
NAO_LEU = "Não consegui ler o conteúdo deste endereço."

Conteudo = Pagina | Documento


def ler(tipo: str, informado: str, url: str, corpo: bytes) -> Conteudo:
    if tipo == "pdf":
        return ler_pdf(corpo)
    texto = decodificar(corpo, informado)
    return ler_html(texto, url) if tipo == "html" else ler_texto_simples(texto)


def extrair(baixado: Baixado, prazo: float = PRAZO) -> Conteudo:
    cabecalho = json.dumps([baixado.tipo, baixado.tipo_informado, baixado.url]).encode()
    ambiente = {nome: os.environ[nome] for nome in DO_SISTEMA if nome in os.environ}
    try:
        saida = subprocess.run(
            COMANDO,
            input=cabecalho + b"\n" + baixado.corpo,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=ambiente | {"PYTHONPATH": str(RAIZ)},
            timeout=prazo,
            check=True,
        ).stdout
    except subprocess.TimeoutExpired:
        raise LeituraFalhou(DEMOROU) from None
    except OSError, subprocess.CalledProcessError:
        raise LeituraFalhou(NAO_LEU) from None
    lido = json.loads(saida)
    if "falha" in lido:
        raise LeituraFalhou(lido["falha"])
    return Documento(**lido) if baixado.tipo == "pdf" else Pagina(**lido)


def main() -> None:
    with suppress(ImportError):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORIA, MAX_MEMORIA))
    logging.disable()
    cabecalho, _, corpo = sys.stdin.buffer.read().partition(b"\n")
    try:
        saida = asdict(ler(*json.loads(cabecalho), corpo))
    except LeituraFalhou as falha:
        saida = {"falha": str(falha)}
    sys.stdout.write(json.dumps(saida))


if __name__ == "__main__":
    main()
