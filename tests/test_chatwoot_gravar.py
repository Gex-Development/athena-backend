from contextlib import nullcontext
from pathlib import Path

import httpx
import pytest

from athena.ferramentas.chatwoot import estado
from athena.ferramentas.chatwoot import gravar as modulo
from athena.ferramentas.chatwoot.estado import UltimaGravacao
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.chatwoot.travas import TravaChatwoot
from athena.ferramentas.contratos import EntradaGravacao
from tests.chatwoot_falso import Chatwoot, conversa, mensagem
from tests.test_chatwoot_escrita import cliente

PACOTE = Path(modulo.__file__).parents[2]
NOTA = "Sugestão da Athena."
OUTRA = "Outra sugestão."
CONVERSA = "/conversations/702"
COMPLETA = {
    "atributos": {"ia_motivo": "rastreio", "ia_risco": 0.4},
    "etiquetas": ["ia-sugeriu"],
    "celula": "sac",
    "mensagem_id": 7,
    "nota_privada": NOTA,
}
TUDO = ["ia_motivo", "ia_risco", "etiqueta:ia-sugeriu", "celula", "nota_privada"]


@pytest.fixture
def falso(monkeypatch):
    ultimas, notas = {}, {}
    monkeypatch.setattr(estado, "trava_da_conversa", lambda *_: nullcontext())
    monkeypatch.setattr(estado, "ler_ultima", lambda _, c: ultimas.get(c, UltimaGravacao()))
    monkeypatch.setattr(estado, "salvar", lambda _, c, nova: ultimas.update({c: nova}))
    monkeypatch.setattr(estado, "ler_notas", lambda *_: dict(notas))
    monkeypatch.setattr(estado, "salvar_nota", lambda _, c, m, nota: notas.update({m: nota}))
    return Chatwoot([conversa(702, custom_attributes={"order": "A1"}, labels=["vip"])])


def gravar(falso, **campos):
    entrada = EntradaGravacao(conversa_id=702, **campos or COMPLETA)
    return modulo.chatwoot_gravar(entrada, cliente(falso, chatwoot_times="sac=3,retencao=4"), None)


def notas(falso):
    return [m["content"] for m in falso.mensagens[702]]


def test_grava_na_ordem_e_repetir_nao_escreve_de_novo(falso, monkeypatch):
    prazos = []
    monkeypatch.setattr(modulo, "Prazo", lambda s: prazos.append(s) or Prazo(s))
    for _ in range(2):
        saida = gravar(falso)
        assert (saida.gravados, saida.preservados_do_humano) == (TUDO, [])
    assert gravar(falso, etiquetas=["sms"], nota_privada="").gravados == ["etiqueta:sms"]

    feitos = ["custom_attributes", "labels", "assignments", "messages", "labels"]
    assert [recurso for recurso, _ in falso.corpos()] == feitos
    atual = falso.conversas[702]
    assert atual["custom_attributes"] == {"order": "A1", "ia_motivo": "rastreio", "ia_risco": 0.4}
    assert atual["labels"] == ["vip", "ia-sugeriu", "sms"]
    assert prazos == [30.0] * 3
    saida = gravar(falso, atributos={"ia_risco": 0.9}, celula="retencao")
    assert (saida.gravados, saida.preservados_do_humano) == (["ia_risco", "celula"], [])
    assert (atual["custom_attributes"]["ia_risco"], atual["meta"]["team"]["id"]) == (0.9, 4)


def anotar(falso, mensagem_id, nota):
    return gravar(falso, mensagem_id=mensagem_id, nota_privada=nota)


def test_nunca_sobrescreve_o_que_o_humano_mudou(falso):
    gravar(falso)
    humano = {"order": "A1", "ia_motivo": "garantia", "ia_prioridade": "P0"}
    falso.conversas[702] |= {"custom_attributes": humano, "labels": ["vip"]}

    ficam = {"ia_motivo": "fraude", "ia_risco": 0.9, "ia_prioridade": "P0"}
    novos = ficam | {"ia_celula": "sac"}
    saida = gravar(falso, atributos=novos, etiquetas=["ia-sugeriu", "sms"])
    assert saida.gravados == ["ia_celula", "etiqueta:sms"]
    assert saida.preservados_do_humano == [*ficam, "etiqueta:ia-sugeriu"]
    atual = falso.conversas[702]
    assert atual["custom_attributes"] == humano | {"ia_celula": "sac"}
    assert atual["labels"] == ["vip", "sms"]


@pytest.mark.parametrize(("gravado", "time"), [(True, 9), (False, 3)])
def test_time_posto_por_humano_ate_a_consulta_de_times_fica(falso, gravado, time):
    if gravado:
        gravar(falso)
    durante(falso, "/teams", meta={"team": {"id": time}})
    assert gravar(falso, celula="sac").preservados_do_humano == ["celula"]
    assert falso.conversas[702]["meta"]["team"] == {"id": time}


def perder_resposta(falso, recurso, aplicou=True, rele=True, depois=(), **campos):
    normal = falso.escrever

    def escrever(caminho, corpo):
        if not caminho.endswith(recurso):
            return normal(caminho, corpo)
        if aplicou:
            normal(caminho, corpo)
        falso.conversas[702] |= depois
        if not rele:
            falso.fixas |= dict.fromkeys([CONVERSA, f"{CONVERSA}/messages"], httpx.Response(404))
        raise httpx.ReadTimeout("x")

    falso.escrever = escrever
    with pytest.raises(FalhaChatwoot, match="tempo"):
        gravar(falso, **campos)
    falso.escrever = normal
    falso.fixas.clear()


@pytest.mark.parametrize("rele", [True, False])
@pytest.mark.parametrize("aplicou", [True, False])
@pytest.mark.parametrize("recurso", ["custom_attributes", "labels", "assignments", "messages"])
def test_tempo_esgotado_nao_vira_edicao_humana_nem_nota_repetida(falso, recurso, aplicou, rele):
    perder_resposta(falso, recurso, aplicou, rele)
    assert gravar(falso).gravados == TUDO
    assert notas(falso) == [NOTA]


@pytest.mark.parametrize("aplicou", [True, False])
def test_uma_nota_por_mensagem_mesmo_com_outro_texto(falso, aplicou):
    for mensagem_id, nota in [(7, NOTA), (7, NOTA), (7, OUTRA), (8, NOTA), (7, OUTRA), (8, OUTRA)]:
        assert anotar(falso, mensagem_id, nota).gravados == ["nota_privada"]
    perder_resposta(falso, "messages", aplicou, mensagem_id=9, nota_privada=NOTA)
    anotar(falso, 9, NOTA)
    assert notas(falso) == [NOTA] * 3


@pytest.mark.parametrize(("aplicou", "ficam"), [(True, [NOTA]), (False, [OUTRA])])
def test_texto_novo_depois_da_resposta_perdida_nao_repete_a_nota(falso, aplicou, ficam):
    perder_resposta(falso, "messages", aplicou, rele=False)
    falso.mensagens.setdefault(702, []).extend(mensagem(n) for n in range(1100, 1150))

    anotar(falso, 7, OUTRA)
    anotar(falso, 7, NOTA)
    assert [nota for nota in notas(falso) if not nota.startswith("texto")] == ficam


def test_nota_que_saiu_publica_nao_e_repetida(falso):
    anotar(falso, 8, NOTA)
    normal = falso.escrever
    falso.escrever = lambda caminho, corpo: normal(caminho, corpo | {"private": False})

    for _ in range(2):
        with pytest.raises(TravaChatwoot, match="mensagem_publica"):
            anotar(falso, 7, NOTA)
    assert notas(falso) == [NOTA, NOTA]


def test_nota_achada_nao_depende_de_outra_leitura(falso):
    perder_resposta(falso, "messages", rele=False, mensagem_id=7, nota_privada=NOTA)
    durante(falso, f"{CONVERSA}/messages", labels=["humano"])
    assert anotar(falso, 7, NOTA).gravados == ["nota_privada"]


def test_so_o_que_a_releitura_mostra_fica_como_gravado(falso):
    antigos = {"ia_motivo": "rastreio", "ia_risco": 1, "ia_celula": "sac"}
    novos = {"ia_motivo": "fraude", "ia_risco": 2, "ia_celula": None}
    lido = {"custom_attributes": {"ia_motivo": "fraude", "ia_risco": 5}, "labels": ["sms"]}
    gravar(falso, atributos=antigos)
    perder_resposta(falso, "custom_attributes", depois=lido, atributos=novos)
    perder_resposta(falso, "labels", depois=lido, etiquetas=["sms", "email"])
    falso.conversas[702] |= {"custom_attributes": antigos | {"ia_risco": 5}, "labels": []}

    saida = gravar(falso, atributos=novos, etiquetas=["sms", "email"])
    assert saida.gravados == ["etiqueta:email"]
    assert saida.preservados_do_humano == [*novos, "etiqueta:sms"]


@pytest.mark.parametrize(("antes", "depois"), [(True, 1), (0, False)])
def test_verdadeiro_e_um_sao_valores_diferentes(falso, antes, depois):
    gravar(falso, atributos={"ia_risco": antes})
    perder_resposta(falso, "custom_attributes", aplicou=False, atributos={"ia_risco": depois})
    for valor in (depois, 2):
        assert gravar(falso, atributos={"ia_risco": valor}).gravados == ["ia_risco"]


def test_nota_apagada_por_humano_depois_da_resposta_perdida_nao_volta(falso):
    perder_resposta(falso, "messages")
    falso.mensagens[702].clear()
    anotar(falso, 7, NOTA)
    assert notas(falso) == []


@pytest.mark.parametrize("caminho", ["/teams", f"{CONVERSA}/messages"])
def test_conversa_protegida_no_meio_da_gravacao_nao_recebe_mais_nada(falso, caminho):
    perder_resposta(falso, "messages", aplicou=False, rele=False, **COMPLETA | {"celula": None})
    feitos = falso.corpos()
    durante(falso, caminho, labels=["vip", "ia-sugeriu", "humano"])

    with pytest.raises(TravaChatwoot, match="conversa_protegida"):
        gravar(falso, **COMPLETA | {"celula": "sac" if caminho == "/teams" else None})
    assert falso.corpos() == feitos


@pytest.mark.parametrize("rele", [True, False])
@pytest.mark.parametrize(
    ("recurso", "campos", "ficam"),
    [
        ("custom_attributes", {"custom_attributes": {}}, ["ia_motivo", "ia_risco"]),
        ("labels", {"labels": ["vip"]}, ["etiqueta:ia-sugeriu"]),
        ("assignments", {"meta": {}}, ["celula"]),
    ],
)
def test_o_que_o_humano_desfez_apos_resposta_perdida_fica(falso, recurso, campos, ficam, rele):
    perder_resposta(falso, recurso, rele=rele)
    if not rele:
        gravar(falso)
    falso.conversas[702] |= campos
    assert gravar(falso).preservados_do_humano == ficam
    assert falso.conversas[702].items() >= campos.items()


def durante(falso, caminho, **campos):
    normal = falso.dados

    def dados(pedido, params):
        if pedido == caminho:
            falso.conversas[702] |= campos
        return normal(pedido, params)

    falso.dados = dados


@pytest.mark.parametrize(
    ("campos", "motivo"),
    [
        ({"atributos": {"order": "x"}}, "atributo_desconhecido"),
        ({"etiquetas": ["humano"]}, "etiqueta_proibida"),
        ({"celula": "48h"}, "celula_sem_time"),
        ({"nota_privada": "fale com ana@exemplo.com"}, "dado_pessoal"),
        ({"nota_privada": " "}, "nota_invalida"),
        ({"mensagem_id": None}, "nota_sem_mensagem"),
    ],
)
def test_um_campo_recusado_barra_tudo_antes_de_qualquer_pedido(falso, campos, motivo):
    with pytest.raises(TravaChatwoot, match=motivo):
        gravar(falso, **COMPLETA | campos)
    assert falso.pedidos == []


def test_so_chatwoot_gravar_usa_o_cliente_de_escrita():
    usam = [a for a in PACOTE.rglob("*.py") if "ClienteEscrita" in a.read_text(encoding="utf-8")]
    assert sorted(a.name for a in usam) == ["escrita.py", "gravar.py"]
