import httpx
import pytest

from athena.config.settings import Settings
from athena.ferramentas.chatwoot import escrita as modulo
from athena.ferramentas.chatwoot.escrita import (
    MAX_PAGINAS,
    ROTAS_ESCRITA,
    ClienteEscrita,
    NotaIncerta,
    resumo_da_nota,
)
from athena.ferramentas.chatwoot.gravar import PRAZO_DA_GRAVACAO
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.chatwoot.travas import TravaChatwoot
from athena.ferramentas.contratos import Celula
from tests.chatwoot_falso import CLIENTE, Chatwoot, conversa, mensagem

CONVERSA = "/conversations/702"
BASE = {
    "database_url": "postgresql://u:s@h/db",
    "chatwoot_api_url": "https://chat.exemplo.com",
    "chatwoot_conta": 1,
    "chatwoot_api_token": "token-inventado",
    "chatwoot_caixas": "62,70",
    "chatwoot_caixas_atendimento": "62",
    "chatwoot_times": "sac=3,retencao=99",
}
NOTA = "Sugestão da Athena."
ESCRITAS = {
    "custom_attributes": lambda e, alvo: e.gravar_atributos(alvo, {"ia_risco": 1}, Prazo()),
    "labels": lambda e, alvo: e.acrescentar_etiquetas(alvo, ["sms"], Prazo()),
    "assignments": lambda e, alvo: e.definir_time(alvo, 3, Prazo()),
    "messages": lambda e, alvo: e.nota_privada(alvo, NOTA, Prazo()),
}
PROIBIDAS = {
    "atributo_desconhecido": lambda e, alvo: e.gravar_atributos(alvo, {"order": "B2"}, Prazo()),
    "etiqueta_proibida": lambda e, alvo: e.acrescentar_etiquetas(alvo, ["humano"], Prazo()),
    "celula_sem_time": lambda e, alvo: e.definir_time(alvo, 4, Prazo()),
    "nota_invalida": lambda e, alvo: e.nota_privada(alvo, " ", Prazo()),
    "dado_pessoal": lambda e, alvo: e.nota_privada(alvo, f"fale com {CLIENTE}", Prazo()),
}
ID_ENORME = f'{{"private": true, "id": {2**63}}}'
RESPOSTAS = dict.fromkeys(('{"private": false, "id": 1}', "{}", "[]"), "mensagem_publica")
RESPOSTAS |= dict.fromkeys(('{"private": true}', "oi", ID_ENORME), "resposta_invalida")


def achar(escrita, alvo, texto=NOTA, mensagem=7, outras=()):
    return escrita.achar_nota(alvo, resumo_da_nota(texto), mensagem, outras, Prazo())


@pytest.fixture
def falso():
    antigos = {"order": "A1", "ia_motivo": "garantia", "ia_risco": True}
    return Chatwoot([conversa(702, custom_attributes=antigos, labels=["vip"])])


def cliente(falso, **valores):
    return ClienteEscrita(Settings(**BASE | {"chatwoot_escrita": True} | valores), falso.http)


def abrir(falso):
    escrita = cliente(falso)
    return escrita, escrita.abrir(702, Prazo())


def test_desligada_por_padrao_nem_monta():
    with pytest.raises(TravaChatwoot, match="escrita_desligada"):
        ClienteEscrita(Settings(**BASE))


@pytest.mark.parametrize(("caixas", "pedidos"), [("70", [CONVERSA]), ("", [])])
def test_conversa_de_caixa_so_de_leitura_ou_protegida_nao_abre(falso, caixas, pedidos):
    with pytest.raises(TravaChatwoot, match="caixa_fora_da_lista"):
        cliente(falso, chatwoot_caixas_atendimento=caixas).abrir(702, Prazo())
    assert falso.caminhos() == pedidos
    falso.conversas[702]["labels"] = ["humano"]
    with pytest.raises(TravaChatwoot, match="conversa_protegida"):
        abrir(falso)


@pytest.mark.parametrize("troca", [{"caixa": 70}, {"conta": 3}, {"etiquetas": ("humano",)}])
def test_alvo_e_conferido_de_novo_em_cada_escrita(falso, troca):
    escrita, alvo = abrir(falso)
    trocado = alvo.model_copy(update=troca)
    for usar in (*ESCRITAS.values(), achar):
        with pytest.raises(TravaChatwoot, match="caixa_fora_da_lista|conversa_protegida"):
            usar(escrita, trocado)
    assert falso.caminhos() == [CONVERSA]


def test_atributos_e_etiquetas_entram_sem_apagar_os_outros(falso):
    escrita, alvo = abrir(falso)

    escrita.gravar_atributos(alvo, {"ia_motivo": "rastreio", "ia_risco": 0.4}, Prazo())
    escrita.acrescentar_etiquetas(alvo, ["ia-sugeriu", "ia-sugeriu"], Prazo())
    todos = {"order": "A1", "ia_motivo": "rastreio", "ia_risco": 0.4}
    assert falso.corpos() == [
        ("custom_attributes", {"custom_attributes": todos}),
        ("labels", {"labels": ["vip", "ia-sugeriu"]}),
    ]


def test_time_vai_sozinho_e_so_se_existir(falso):
    escrita, alvo = abrir(falso)
    escrita.conferir_time(3, Prazo())
    escrita.definir_time(alvo, escrita.time_da(Celula.SAC), Prazo())
    assert falso.corpos() == [("assignments", {"team_id": 3})]
    assert falso.caminhos()[-2:] == [f"{CONVERSA}/assignments", CONVERSA]
    with pytest.raises(TravaChatwoot, match="celula_sem_time"):
        escrita.conferir_time(99, Prazo())
    with pytest.raises(TravaChatwoot, match="celula_sem_time"):
        escrita.time_da(Celula.H48)
    with pytest.raises(TravaChatwoot, match="celula_sem_time"):
        escrita.definir_time(alvo, 3.0, Prazo())
    falso.fixas["/teams"] = httpx.Response(200, json={})
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        escrita.conferir_time(3, Prazo())


def test_nota_sai_privada_e_e_reconhecida_depois(falso):
    escrita, alvo = abrir(falso)

    assert achar(escrita, alvo) is None
    assert escrita.nota_privada(alvo, NOTA, Prazo()) == 1001
    corpo = {"content": NOTA, "message_type": "outgoing", "private": True}
    assert falso.corpos() == [("messages", corpo)]
    assert achar(escrita, alvo, f" {NOTA} ") == 1001
    assert achar(escrita, alvo, outras=[1001]) is achar(escrita, alvo, mensagem=1001) is None
    falso.mensagens[702][0]["private"] = False
    with pytest.raises(TravaChatwoot, match="mensagem_publica"):
        achar(escrita, alvo)
    falso.mensagens[702][0]["message_type"] = 0
    assert achar(escrita, alvo) is None
    assert resumo_da_nota("\ud800") != resumo_da_nota("")


def test_procura_a_nota_ate_a_mensagem_que_a_pediu(falso):
    escrita, alvo = abrir(falso)
    falso.mensagens[702] = [mensagem(n) for n in range(1, 101)]
    falso.mensagens[702][59] |= {"content": NOTA, "message_type": 1, "private": True}

    assert achar(escrita, alvo, mensagem=50) == 60
    buscas = [dict(p.url.params) for p in falso.pedidos[1:]]
    assert buscas == [{}, {"before": "81"}, {"before": "61"}]
    falso.mensagens[702] = [mensagem(90, conversation_id=703)]
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        achar(escrita, alvo)
    repetida = {"payload": [mensagem(90)]}
    falso.fixas[f"{CONVERSA}/messages"] = httpx.Response(200, json=repetida)
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        achar(escrita, alvo)


def test_busca_que_passa_do_teto_de_paginas_fica_incerta(falso):
    escrita, alvo = abrir(falso)
    falso.mensagens[702] = [mensagem(n) for n in range(8, 8 + 20 * MAX_PAGINAS)]
    feitos = len(falso.pedidos)

    assert achar(escrita, alvo, mensagem=8) is None
    with pytest.raises(NotaIncerta):
        achar(escrita, alvo, mensagem=7)
    assert len(falso.pedidos) == feitos + 2 * MAX_PAGINAS


def test_busca_que_passa_do_prazo_proprio_fica_incerta(falso, monkeypatch):
    escrita, alvo = abrir(falso)
    assert modulo.PRAZO_DA_BUSCA < PRAZO_DA_GRAVACAO
    falso.fixas[f"{CONVERSA}/messages"] = httpx.Response(404)
    with pytest.raises(FalhaChatwoot, match="nao_encontrado"):
        achar(escrita, alvo)

    monkeypatch.setattr(modulo, "PRAZO_DA_BUSCA", 0)
    with pytest.raises(NotaIncerta) as falha:
        achar(escrita, alvo)
    assert NOTA not in str(falha.value)


@pytest.mark.parametrize("resposta", RESPOSTAS)
def test_resposta_da_nota_sem_private_ou_sem_numero_falha(falso, resposta):
    falso.fixas[f"POST {CONVERSA}/messages"] = httpx.Response(200, text=resposta)
    with pytest.raises((TravaChatwoot, FalhaChatwoot), match=RESPOSTAS[resposta]):
        ESCRITAS["messages"](*abrir(falso))


@pytest.mark.parametrize("recurso", ["custom_attributes", "labels", "assignments"])
def test_gravacao_que_nao_aparece_na_releitura_falha(falso, recurso):
    falso.fixas[f"POST {CONVERSA}/{recurso}"] = httpx.Response(200, json={})
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        ESCRITAS[recurso](*abrir(falso))


@pytest.mark.parametrize("motivo", PROIBIDAS)
def test_dado_proibido_nao_sai(falso, motivo):
    with pytest.raises(TravaChatwoot, match=motivo):
        PROIBIDAS[motivo](*abrir(falso))
    assert falso.corpos() == []


def test_conversa_de_outro_numero_nao_serve(falso):
    falso.fixas[CONVERSA] = httpx.Response(200, json=falso.conversas[702] | {"id": 703})
    with pytest.raises(FalhaChatwoot, match="resposta_invalida"):
        abrir(falso)
    with pytest.raises(FalhaChatwoot, match="rota_recusada"):
        cliente(falso).abrir("702", Prazo())


def test_so_quatro_rotas_escrevem_e_nenhuma_toca_contato_status_pessoa_ou_mensagem_publica():
    escrevem = {r.modelo: (r.campos, r.fixos) for r in ROTAS_ESCRITA if r.metodo != "GET"}
    base = "/conversations/{numero}"
    assert escrevem == {
        f"{base}/custom_attributes": ({"custom_attributes"}, {}),
        f"{base}/labels": ({"labels"}, {}),
        f"{base}/assignments": ({"team_id"}, {}),
        f"{base}/messages": ({"content"}, {"message_type": "outgoing", "private": True}),
    }
