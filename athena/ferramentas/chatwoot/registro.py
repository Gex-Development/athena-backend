from collections.abc import Callable, Mapping
from typing import Any

from athena.ferramentas.chatwoot.busca import buscar_conversas, consultar_contato
from athena.ferramentas.chatwoot.leitura import ClienteLeitura
from athena.ferramentas.chatwoot.ler import ler_conversa
from athena.ferramentas.chatwoot.rotas import Prazo
from athena.ferramentas.registro import Ferramenta

BUSCAR = (
    "Busca as conversas recentes de um cliente no Chatwoot (atendimentos por WhatsApp, chat do "
    "site, e-mail etc.) por telefone, e-mail, nome ou número da conversa. Use sempre que o "
    "analista informar um desses dados, antes de responder. Devolve as mais recentes primeiro: "
    "número da conversa (#), status, caixa de entrada, canal, contato e datas. Não procura "
    "palavras dentro das mensagens: o alcance dessa busca no histórico não foi verificado. "
    "Para ler o que foi conversado, use chatwoot_ler_conversa com o número."
)
LER = (
    "Lê uma conversa do Chatwoot pelo número (#) mostrado na tela: cabeçalho (status, canal, "
    "contato, datas) e as mensagens em ordem cronológica, indicando quem escreveu (cliente, "
    "agente, bot ou sistema) e as notas internas (só a equipe vê). Traz JUNTO as outras "
    "conversas do mesmo cliente (mesmo contato, e-mail ou telefone), com a contagem por status: "
    "cada mensagem nova do cliente pode ter aberto outra conversa, então o contexto real está na "
    "soma delas. Use para resumir o que o cliente disse e o que já foi respondido, juntando todas."
)
CONTATO = (
    "Dados do contato no Chatwoot (nome, e-mail, telefone) por telefone ou e-mail, com as 5 "
    "conversas mais recentes de cada contato encontrado (o mesmo cliente pode ter um contato por "
    "canal)."
)
TELEFONE = {"type": "string", "description": "Telefone do cliente em qualquer formato."}
EMAIL = {"type": "string", "description": "E-mail do cliente."}
NOME = {"type": "string", "description": "Nome do cliente (ou parte dele)."}
NUMERO = {"type": "integer", "description": "Número da conversa no Chatwoot (o # da tela)."}

type Consulta = Callable[[ClienteLeitura, Mapping[str, Any], Prazo], dict[str, Any]]


def _ate(maximo: int, descricao: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": 1, "maximum": maximo, "description": descricao}


def ferramentas_chatwoot(leitor: ClienteLeitura) -> list[Ferramenta]:
    def usar(consulta: Consulta) -> Callable[[Mapping[str, Any]], dict[str, Any]]:
        return lambda argumentos: consulta(leitor, argumentos, Prazo())

    conversas = _ate(20, "Quantas conversas trazer (padrão 10).")
    mensagens = _ate(200, "Quantas mensagens mais recentes trazer (padrão 80).")
    cliente = {"telefone": TELEFONE, "email": EMAIL}
    busca = cliente | {"nome": NOME, "conversa": NUMERO, "limite": conversas}
    leitura = {"conversa": NUMERO, "limite": mensagens}
    return [
        Ferramenta("chatwoot_buscar_conversas", BUSCAR, busca, usar(buscar_conversas)),
        Ferramenta(
            "chatwoot_ler_conversa", LER, leitura, usar(ler_conversa), ("conversa",), 62_000
        ),
        Ferramenta("chatwoot_contato", CONTATO, cliente, usar(consultar_contato)),
    ]
