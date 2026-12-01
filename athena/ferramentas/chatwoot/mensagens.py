import json
from collections.abc import Iterable, Mapping
from typing import Any

from athena.ferramentas.chatwoot.formatos import compacto, data_br
from athena.ferramentas.chatwoot.modelos import Anexo, Mensagem
from athena.ferramentas.mascara import mascarar

MAX_ANEXO = 120
TIPOS_DE_ANEXO = {
    "image": "imagem",
    "audio": "áudio",
    "video": "vídeo",
    "file": "arquivo",
    "location": "localização",
    "fallback": "link",
    "share": "compartilhamento",
    "story_mention": "menção em story",
    "contact": "contato",
    "ig_reel": "reel",
}


def _cortar(texto: str, maximo: int, aviso: str) -> str:
    return texto if len(texto) <= maximo else texto[:maximo] + aviso


def que_cabem(itens: Iterable[Mapping[str, Any]], maximo: int) -> list[Mapping[str, Any]]:
    cabem, usado = [], 0
    for item in itens:
        usado += len(json.dumps(item, ensure_ascii=False, separators=(",", ":"))) + 1
        if usado > maximo:
            break
        cabem.append(item)
    return cabem


def quem_escreveu(mensagem: Mensagem) -> str:
    autor = (mensagem.autor or "").lower()
    if mensagem.tipo == 2:
        return "sistema"
    if mensagem.tipo == 0 or autor == "contact":
        return "cliente"
    return "agente" if autor == "user" else "bot"


def anexo_saida(anexo: Anexo) -> str:
    nome = _cortar(mascarar((anexo.nome or "").strip()), MAX_ANEXO, "…")
    return nome or TIPOS_DE_ANEXO.get(anexo.tipo or "", "anexo")


def mensagem_saida(mensagem: Mensagem, maximo: int, aviso: str) -> dict[str, Any]:
    return compacto(
        {
            "de": quem_escreveu(mensagem),
            "em": data_br(mensagem.criada_em),
            "nota_interna": mensagem.privada,
            "texto": _cortar(mascarar((mensagem.texto or "").strip()), maximo, aviso),
        }
    )
