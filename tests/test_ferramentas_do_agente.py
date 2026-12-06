import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from agno.agent import Agent
from agno.agent._tools import parse_tools
from agno.models.openrouter import OpenRouter
from agno.run import RunContext
from agno.tools.function import FunctionCall

from athena.agentes import ferramentas as modulo
from athena.agentes.ferramentas import (
    DE_VARIOS,
    SEM_CONVERSA,
    SEM_LAKE,
    SEM_PEDIDO,
    funcoes_do_atendimento,
)
from athena.agentes.pedido import Fontes
from athena.config.settings import Settings
from athena.eventos.medicao import Passo
from athena.ferramentas.regras import CELULA_POR_MOTIVO
from athena.identificacao.pedidos import Item
from tests.chatwoot_falso import CLIENTE, Chatwoot, conversa, mensagem
from tests.configuracao_falsa import EngineFalsa
from tests.openrouter_falso import OpenRouterFalso
from tests.test_buscador_do_fluxo import COBRADO, T0, LakeCaido, LakeFalso, Rastreios, completo
from tests.test_chatwoot_escrita import BASE

NOMES = [
    "classificar_conversa",
    "medir_irritacao",
    "lake_buscar_pedido",
    "lake_ficha_pedido",
    "lake_rastreio",
    "calcular_risco",
    "buscar_conhecimento",
    "definir_oferta",
    "checar_resposta",
    "conteudo_abrir",
    "calendario_eua",
    "chatwoot_buscar_conversas",
    "chatwoot_ler_conversa",
    "chatwoot_contato",
]
EM_BRANCO = {"codigo": "AAAA1111", "plataforma": " "}
OFERTA = {"codigo": "AAAA1111", "motivo": "arrependimento", "recusas_anteriores": 0}


@pytest.fixture
def medidas(monkeypatch):
    gravadas = []
    monkeypatch.setattr(modulo, "gravar_medicao", lambda _, medicao: gravadas.append(medicao))
    monkeypatch.setattr("athena.agentes.ligacoes.certificados", lambda *_: {})
    return gravadas


def recente(**campos):
    vendido = COBRADO | {"comprado_em": datetime.now(UTC)} | campos
    return completo(itens=(Item(codigo="AAAA1111", **vendido),))


def funcoes(fontes=None, ia=None, engine=None, **campos):
    falso = Chatwoot([conversa(702), conversa(703, inbox_id=99)])
    falso.mensagens[702] = [mensagem(1, content="Where is my order?"), mensagem(2, private=True)]
    ajustes = Settings(**BASE | {"openrouter_api_key": "chave"} | campos)
    fontes = Fontes(LakeFalso(recente()), None, Rastreios()) if fontes is None else fontes
    ia = ia or OpenRouterFalso()
    return {f.name: f for f in funcoes_do_atendimento(ajustes, engine, fontes, ia.http, falso.http)}


def usar(nome, prontas=None, **argumentos):
    prontas = prontas or funcoes()
    saida = FunctionCall(function=prontas[nome], arguments=argumentos).execute()
    return json.loads(saida.result)


def test_o_agente_recebe_as_mesmas_ferramentas_do_fluxo_e_nenhuma_escreve():
    prontas = funcoes()
    contexto = RunContext(run_id="1", session_id="1")
    lidas = parse_tools(Agent(), list(prontas.values()), OpenRouter(), contexto)

    assert [f.name for f in lidas] == list(prontas) == NOMES
    esquemas = json.dumps([f.to_dict() for f in lidas])
    assert "$ref" not in esquemas and "$defs" not in esquemas
    propriedades = prontas["definir_oferta"].parameters["properties"]
    assert propriedades["motivo"]["enum"] == list(CELULA_POR_MOTIVO)
    assert prontas["definir_oferta"].parameters["required"] == ["codigo", "motivo"]
    assert "email" in prontas["checar_resposta"].parameters["properties"]["canal"]["enum"]
    assert not any(f.has_side_effects for f in lidas)


@pytest.mark.parametrize(
    ("campos", "nomes"),
    [
        ({"openrouter_api_key": None}, NOMES[2:]),
        ({"chatwoot_caixas": ""}, NOMES[2:-3]),
        ({"chatwoot_api_token": None}, NOMES[2:-3]),
    ],
)
def test_sem_chave_ou_sem_caixa_as_ferramentas_de_conversa_ficam_de_fora(campos, nomes):
    assert list(funcoes(chatwoot_caixas_atendimento="", **campos)) == nomes


def test_classificar_e_medir_leem_a_conversa_e_gravam_o_custo_do_chat(medidas):
    prontas = funcoes()

    lida = usar("classificar_conversa", prontas, conversa=702)
    irritacao = usar("medir_irritacao", prontas, conversa=702)

    assert lida["classificacao"]["motivo"] == "entrega_pedido"
    assert irritacao["irritacao"] == 2
    vistas = [(m.passo, m.conversa_id, m.chamadas_ia, m.custo_usd) for m in medidas]
    assert vistas == [(Passo.CHAT, 702, 2, 0.02), (Passo.CHAT, 702, 1, 0.01)]


def test_conversa_de_outra_caixa_nao_e_lida(medidas):
    assert usar("classificar_conversa", conversa=703) == {"erro": SEM_CONVERSA}
    assert medidas == []


def test_pedido_ficha_e_rastreio_saem_do_lake():
    [achado] = usar("lake_buscar_pedido", email="ana@exemplo.com")["pedidos"]
    ficha = usar("lake_ficha_pedido", codigo="aaaa1111")["ficha"]
    [envio] = usar("lake_rastreio", codigo="AAAA1111", plataforma="buygoods")["rastreios"]

    assert (achado["codigo"], achado["permite_automatico"]) == ("AAAA1111", True)
    assert Decimal(ficha["valor_sem_taxas_usd"]) == 90
    assert envio["codigo_rastreio"] == "buygoods-AAAA1111"


@pytest.mark.parametrize(
    ("nome", "argumentos"),
    [
        ("lake_buscar_pedido", {"email": "ana@exemplo.com"}),
        ("lake_ficha_pedido", {"codigo": "AAAA1111"}),
        ("lake_rastreio", {"codigo": "AAAA1111", "plataforma": "buygoods"}),
        ("definir_oferta", OFERTA),
        ("calcular_risco", {"motivo": "outro", "irritacao": 1, "codigo": "AAAA1111"}),
    ],
)
def test_sem_lake_ou_com_o_lake_caido_a_ferramenta_avisa_e_nao_inventa(nome, argumentos, caplog):
    sem = usar(nome, funcoes(Fontes()), **argumentos)
    with caplog.at_level(logging.DEBUG):
        caido = usar(nome, funcoes(Fontes(LakeCaido(), None, LakeCaido())), **argumentos)

    assert sem == {"erro": SEM_LAKE}
    assert "falhou agora" in caido["erro"]
    assert "segredo-do-cliente" not in caplog.text and "ana@exemplo.com" not in caplog.text


@pytest.mark.parametrize(
    ("trocas", "percentual", "humano"),
    [
        ({}, "0.05", False),
        ({"irritacao": 5}, "0.15", False),
        ({"recusas_anteriores": 2}, "0.15", False),
        ({"recusas_anteriores": None}, "0.05", True),
    ],
)
def test_oferta_vem_da_tabela_com_a_base_lida_do_pedido(trocas, percentual, humano):
    oferta = usar("definir_oferta", **OFERTA | trocas)["oferta"]

    assert Decimal(oferta["percentual"]) == Decimal(percentual)
    assert (Decimal(oferta["base_usd"]), oferta["precisa_humano"]) == (90, humano)


def test_oferta_segue_as_travas_do_fluxo():
    fora = usar("definir_oferta", **OFERTA | {"motivo": "entrega_pedido"})

    assert fora == {"oferta": None, "sem_oferta": "motivo"}
    assert usar("definir_oferta", **OFERTA | {"codigo": "ZZZZ9999"}) == {"erro": SEM_PEDIDO}


def test_oferta_de_grupo_com_mais_de_um_pedido_e_de_uma_pessoa():
    dois = completo("GRUPO777", codigos=("AAAA1111", "BBBB2222"))
    prontas = funcoes(Fontes(LakeFalso(dois)))

    oferta = usar("definir_oferta", prontas, **OFERTA)["oferta"]
    do_grupo = OFERTA | {"codigo": "GRUPO777"}
    texto = {"texto": "We can refund US$ 9.00.", "canal": "email", "oferta": do_grupo}

    assert (Decimal(oferta["valor_usd"]), oferta["precisa_humano"]) == (Decimal("4.50"), True)
    assert usar("definir_oferta", prontas, **do_grupo) == {"erro": DE_VARIOS}
    assert usar("checar_resposta", prontas, **texto) == {"erro": DE_VARIOS}


@pytest.mark.parametrize(
    ("troca", "valor"),
    [({"sem_taxas_usd": Decimal(0)}, "0"), ({"comprado_em": T0.replace(year=2025)}, "4.50")],
)
def test_oferta_de_valor_zero_ou_fora_da_garantia_e_de_uma_pessoa(troca, valor):
    fontes = Fontes(LakeFalso(recente(**troca)))
    oferta = usar("definir_oferta", funcoes(fontes), **OFERTA)["oferta"]

    assert (Decimal(oferta["valor_usd"]), oferta["precisa_humano"]) == (Decimal(valor), True)


def test_plataforma_vale_com_maiuscula_e_espaco_em_volta():
    plataforma = {"codigo": "AAAA1111", "plataforma": " BuyGoods "}

    assert usar("lake_ficha_pedido", **plataforma)["status"] == "encontrada"
    assert usar("definir_oferta", **OFERTA | plataforma)["oferta"]
    [envio] = usar("lake_rastreio", **plataforma)["rastreios"]
    assert envio["codigo_rastreio"] == "buygoods-AAAA1111"


def test_risco_usa_a_mesma_regra_do_fluxo():
    sem = usar("calcular_risco", motivo="saude", irritacao=5)
    com = usar("calcular_risco", motivo="entrega_pedido", irritacao=1, codigo="AAAA1111")

    assert (sem["score"], sem["prioridade"], sem["celula"]) == (0.15, "P3", "retencao")
    assert (com["score"], com["celula"]) == (0.24, "sac")


def test_risco_conta_a_espera_do_cliente():
    calmo = usar("calcular_risco", motivo="entrega_pedido", irritacao=1)
    parado = usar("calcular_risco", motivo="entrega_pedido", irritacao=1, minutos_sem_resposta=50)

    assert (calmo["score"], parado["score"]) == (0.0, 0.1)


def test_checagem_so_aceita_o_valor_da_oferta_recalculada():
    certa = {"texto": "We can refund US$ 4.50.", "canal": "email", "oferta": OFERTA}

    assert usar("checar_resposta", **certa)["aprovada"]
    assert not usar("checar_resposta", **certa | {"texto": "We can refund US$ 40.00."})["aprovada"]
    assert not usar("checar_resposta", texto="It costs US$ 4.50.", canal="sms")["aprovada"]


def test_calendario_calcula_o_prazo_e_recusa_data_errada():
    ontem = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%d")
    saida = usar("calendario_eua", data_inicio=ontem, dias_uteis=5, transportadora="USPS")

    assert saida["prazo"]["dias_uteis"] == 5 and not saida["prazo"]["ja_venceu"]
    assert "hoje_eua" in usar("calendario_eua")
    parametros = funcoes()["calendario_eua"].parameters
    assert list(parametros["properties"]) == ["data_inicio", "dias_uteis", "transportadora"]
    assert parametros["required"] == []
    assert "AAAA-MM-DD" in usar("calendario_eua", data_inicio="ontem")["erro"]
    assert usar("calendario_eua", dias_uteis="x")["erro"] == "Dados inválidos: dias_uteis."


def test_conhecimento_vem_dos_padroes():
    prontas = funcoes(engine=EngineFalsa())

    trechos = usar("buscar_conhecimento", prontas, pergunta="garantia")["trechos"]

    assert 0 < len(trechos) <= 3 and all(t["fonte"] == "padroes-gex.md" for t in trechos)


def test_conhecimento_abre_secao_pelo_titulo_e_sem_nada_lista_os_titulos():
    prontas = funcoes(engine=EngineFalsa())

    aberta = usar("buscar_conhecimento", prontas, secoes=["chargeback"])
    vazia = usar("buscar_conhecimento", prontas, pergunta="xilofone quântico")

    assert aberta["trechos"][0]["titulo"] == "Chargeback (prioridade máxima)"
    assert aberta["disponiveis"] == []
    assert vazia["trechos"] == [] and "SMS" in vazia["disponiveis"]


@pytest.mark.parametrize(
    ("nome", "argumentos", "erro"),
    [
        ("lake_buscar_pedido", {}, "Informe e-mail, telefone ou código."),
        ("lake_buscar_pedido", {CLIENTE: "x"}, "Dados inválidos: campo desconhecido."),
        ("classificar_conversa", {"conversa": CLIENTE}, "Dados inválidos: conversa."),
        ("definir_oferta", OFERTA | {"motivo": CLIENTE}, "Dados inválidos: motivo."),
        ("definir_oferta", OFERTA | {"plataforma": " "}, "Dados inválidos: plataforma."),
        ("lake_ficha_pedido", EM_BRANCO, "Dados inválidos: plataforma."),
        ("lake_rastreio", EM_BRANCO, "Dados inválidos: plataforma."),
        ("calcular_risco", {"motivo": "outro", "irritacao": 9}, "Dados inválidos: irritacao."),
    ],
)
def test_argumento_errado_diz_o_campo_e_nunca_o_valor(nome, argumentos, erro, caplog):
    with caplog.at_level(logging.DEBUG):
        saida = usar(nome, **argumentos)

    assert saida == {"erro": erro}
    assert CLIENTE not in caplog.text
