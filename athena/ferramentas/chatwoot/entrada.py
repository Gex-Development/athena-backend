import re
from typing import Any

from athena.ferramentas.registro import ErroEntrada

MAIOR_NUMERO = 2_147_483_647


def texto(valor: Any) -> str:
    return "" if valor is None else str(valor).strip()


def _inteiro(valor: Any) -> int | None:
    achado = re.fullmatch(r"#?\s*([0-9]{1,12})", texto(valor))
    return int(achado[1]) if achado else None


def numero_da_conversa(valor: Any) -> int:
    numero = _inteiro(valor)
    if numero is None or not 1 <= numero <= MAIOR_NUMERO:
        raise ErroEntrada("Informe o número da conversa (inteiro positivo).")
    return numero


def limite(valor: Any, padrao: int, maximo: int) -> int:
    numero = _inteiro(valor)
    return padrao if numero is None else min(maximo, max(1, numero))
