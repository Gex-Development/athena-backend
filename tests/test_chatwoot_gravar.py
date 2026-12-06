from contextlib import nullcontext
from pathlib import Path

import httpx
import pytest

from athena.ferramentas.chatwoot import escrita, estado
from athena.ferramentas.chatwoot import gravar as modulo
from athena.ferramentas.chatwoot.escrita import NotaIncerta
from athena.ferramentas.chatwoot.estado import UltimaGravacao
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from athena.ferramentas.chatwoot.travas import TravaChatwoot
from athena.ferramentas.contratos import EntradaGravacao
from tests.chatwoot_falso import Chatwoot, conversa, mensagem
from tests.test_chatwoot_escrita import cliente

PACOTE = Path(modulo.__file__).parents[2]
NOTA = "Sugestão da Athena."
OUTRA = "Outra sugestão."
COM_TIME = f"{NOTA}\n\n**📋 Classificação**\n- **Time:** atribuído pela Athena"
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
    monkeypatch.setattr(estado, "marcar_troca", lambda *_: None)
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


def test_so_resolve_a_conversa_com_a_variavel_ligada_e_depois_da_nota(falso):
    pedido = EntradaGravacao(conversa_id=702, mensagem_id=7, nota_privada=NOTA, resolver=True)

    assert modulo.chatwoot_gravar(pedido, cliente(falso), None).gravados == ["nota_privada"]
    assert (falso.corpos()[-1][0], falso.conversas[702]["status"]) == ("messages", "open")

    ligado = cliente(falso, chatwoot_resolver_duplicado=True)
    assert modulo.chatwoot_gravar(pedido, ligado, None).gravados == ["nota_privada", "resolvida"]
    assert falso.corpos()[-1] == ("toggle_status", {"status": "resolved"})
    assert falso.conversas[702]["status"] == "resolved"
    with pytest.raises(FalhaChatwoot, match="rota_recusada"):
        cliente(falso).resolver(ligado.abrir(702, Prazo()), Prazo())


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


def test_agente_que_assumiu_depois_da_leitura_fica_sem_troca_de_time(falso):
    falso.conversas[702]["meta"] |= {"assignee": {"id": 5}}

    assert gravar(falso).gravados == [item for item in TUDO if item != "celula"]
    assert "assignments" not in [recurso for recurso, _ in falso.corpos()]
    fim = notas(falso)[-1].splitlines()[-2:]
    assert fim[0].endswith("a conversa já tem um agente responsável")
    assert fim[1] == "- **Orientação:** repassar a conversa para o time SAC"


def perder_resposta(falso, recurso, aplicou=True, rele=True, depois=(), confirma=False, **campos):
    normal = falso.escrever

    def escrever(caminho, corpo):
        if not caminho.endswith(recurso):
            return normal(caminho, corpo)
        if aplicou:
            normal(caminho, corpo)
        falso.conversas[702] |= depois
        if not rele:
            falso.fixas |= dict.fromkeys([CONVERSA, f"{CONVERSA}/messages"], httpx.Response(404))
        if confirma:
            return {}
        raise httpx.ReadTimeout("x")

    falso.escrever = escrever
    falha = pytest.raises(FalhaChatwoot, match="invalida|encontrado" if confirma else "tempo")
    with nullcontext() if confirma and rele and recurso != "custom_attributes" else falha:
        gravar(falso, **campos)
    falso.escrever = normal
    falso.fixas.clear()


@pytest.mark.parametrize("rele", [True, False])
@pytest.mark.parametrize("aplicou", [True, False])
@pytest.mark.parametrize("recurso", ["custom_attributes", "labels", "assignments", "messages"])
def test_tempo_esgotado_nao_vira_edicao_humana_nem_nota_repetida(falso, recurso, aplicou, rele):
    perder_resposta(falso, recurso, aplicou, rele)
    assert gravar(falso).gravados == TUDO
    assert notas(falso) == [COM_TIME]


@pytest.mark.parametrize("aplicou", [True, False])
def test_uma_nota_por_mensagem_mesmo_com_outro_texto(falso, aplicou):
    for mensagem_id, nota in [(7, NOTA), (7, NOTA), (7, OUTRA), (8, NOTA), (7, OUTRA), (8, OUTRA)]:
        assert anotar(falso, mensagem_id, nota).gravados == ["nota_privada"]
    perder_resposta(falso, "messages", aplicou, mensagem_id=9, nota_privada=NOTA)
    anotar(falso, 9, NOTA)
    assert notas(falso) == [NOTA] * 3


@pytest.mark.parametrize("registro", [True, False])
def test_reclassificada_so_anota_de_novo_com_outro_texto(falso, monkeypatch, registro):
    anotar(falso, 7, NOTA)
    if not registro:
        monkeypatch.setattr(estado, "ler_notas", lambda *_: {})
    for nota in (NOTA, OUTRA, OUTRA):
        gravar(falso, mensagem_id=7, nota_privada=nota, reclassificada=True)
    assert notas(falso) == [NOTA, OUTRA]


@pytest.mark.parametrize("rele", [True, False])
@pytest.mark.parametrize(("aplicou", "times"), [(False, [3]), (True, [4])])
def test_time_que_nao_entrou_nao_fica_como_gravado(falso, aplicou, times, rele):
    gravar(falso)
    perder_resposta(falso, "assignments", aplicou, rele, celula="retencao")
    gravar(falso, atributos={"ia_risco": 0.4})
    assert estado.ler_ultima(None, 702).times == times


@pytest.mark.parametrize(("aplicou", "ficam"), [(True, [COM_TIME]), (False, [OUTRA])])
def test_texto_novo_depois_da_resposta_perdida_nao_repete_a_nota(falso, aplicou, ficam):
    perder_resposta(falso, "messages", aplicou, rele=False)
    falso.mensagens.setdefault(702, []).extend(mensagem(n) for n in range(1100, 1150))

    anotar(falso, 7, OUTRA)
    anotar(falso, 7, NOTA)
    assert [nota for nota in notas(falso) if not nota.startswith("texto")] == ficam


def test_nota_igual_a_de_outra_mensagem_sem_numero_nao_e_adotada_nem_repetida(falso):
    perder_resposta(falso, "messages", rele=False, mensagem_id=7, nota_privada=NOTA)
    perder_resposta(falso, "messages", False, rele=False, mensagem_id=8, nota_privada=NOTA)

    for mensagem_id in (8, 7, 8):
        with pytest.raises(NotaIncerta):
            anotar(falso, mensagem_id, NOTA)
    assert notas(falso) == [NOTA]


@pytest.mark.parametrize("aplicou", [True, False])
def test_resposta_perdida_com_outra_igual_sem_numero_fica_incerta_na_hora(falso, aplicou):
    perder_resposta(falso, "messages", rele=False, mensagem_id=7, nota_privada=NOTA)
    normal = falso.escrever

    def escrever(caminho, corpo):
        if aplicou:
            normal(caminho, corpo)
        raise httpx.ReadTimeout("x")

    falso.escrever = escrever
    with pytest.raises(NotaIncerta):
        anotar(falso, 8, NOTA)
    falso.escrever = normal
    with pytest.raises(NotaIncerta):
        anotar(falso, 8, NOTA)
    assert len(notas(falso)) == 1 + aplicou


def test_procura_que_nao_termina_nao_repete_a_nota(falso, monkeypatch):
    perder_resposta(falso, "messages", rele=False, mensagem_id=7, nota_privada=NOTA)
    monkeypatch.setattr(escrita, "MAX_PAGINAS", 1)
    falso.mensagens[702].extend(mensagem(n) for n in range(1100, 1150))
    feitos = falso.corpos()

    with pytest.raises(NotaIncerta):
        anotar(falso, 7, NOTA)
    assert falso.corpos() == feitos


def test_nota_que_saiu_publica_nao_e_repetida(falso):
    anotar(falso, 8, NOTA)
    normal = falso.escrever
    falso.escrever = lambda caminho, corpo: normal(caminho, corpo | {"private": False})

    for _ in range(2):
        with pytest.raises(TravaChatwoot, match="mensagem_publica"):
            anotar(falso, 7, NOTA)
    assert notas(falso) == [NOTA, NOTA]


def publicar_e_perder(falso):
    normal = falso.escrever

    def escrever(caminho, corpo):
        feito = normal(caminho, corpo | ({"private": False} if "private" in corpo else {}))
        if "private" in corpo:
            raise httpx.ReadTimeout("x")
        return feito

    falso.escrever = escrever


def test_nota_publica_com_a_resposta_perdida_tambem_para_na_hora(falso):
    publicar_e_perder(falso)

    with pytest.raises(TravaChatwoot, match="mensagem_publica"):
        anotar(falso, 7, NOTA)
    with pytest.raises(TravaChatwoot, match="mensagem_publica"):
        anotar(falso, 7, OUTRA)
    assert notas(falso) == [NOTA]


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


DESFEITOS = [
    ("custom_attributes", {"custom_attributes": {}}, ["ia_motivo", "ia_risco"]),
    ("labels", {"labels": ["vip"]}, ["etiqueta:ia-sugeriu"]),
    ("assignments", {"meta": {}}, ["celula"]),
]


@pytest.mark.parametrize("tentou_de_novo", [False, True])
@pytest.mark.parametrize(("recurso", "campos", "ficam"), DESFEITOS)
def test_o_que_o_humano_desfez_apos_resposta_perdida_fica(
    falso, recurso, campos, ficam, tentou_de_novo
):
    perder_resposta(falso, recurso, rele=not tentou_de_novo)
    if tentou_de_novo:
        gravar(falso)
    falso.conversas[702] |= campos
    assert gravar(falso).preservados_do_humano == ficam
    assert falso.conversas[702].items() >= campos.items()


@pytest.mark.parametrize("rele", [True, False])
@pytest.mark.parametrize(("recurso", "campos", "ficam"), DESFEITOS)
def test_limite_sem_resposta_o_que_o_humano_desfez_antes_da_leitura_volta(
    falso, recurso, campos, ficam, rele
):
    perder_resposta(falso, recurso, rele=rele, depois=campos if rele else {})
    falso.conversas[702] |= campos
    saida = gravar(falso)
    assert (saida.gravados, saida.preservados_do_humano) == (TUDO, [])
    assert [feito for feito, _ in falso.corpos()].count(recurso) == 2


def com(motivo, etiquetas, time):
    campos = {"ia_motivo": motivo} if motivo else {}
    meta = {"team": {"id": time}} if time else {}
    return {"custom_attributes": campos, "labels": etiquetas, "meta": meta}


VAZIO, ANTIGO, ATHENA = com(None, [], None), com("rastreio", [], 3), com("fraude", ["sms"], 4)
PEDIDO = {"atributos": {"ia_motivo": "fraude"}, "etiquetas": ["sms"], "celula": "retencao"}
OUTRO = {"atributos": {"ia_motivo": "saude"}, "etiquetas": ["sms"], "celula": "sac"}
VISTO_NA_NOTA = {"mensagem_id": 8, "nota_privada": NOTA}
DO_HUMANO = ["ia_motivo", "etiqueta:sms", "celula"]
CAMPOS = list(zip(["custom_attributes", "labels", "meta"], PEDIDO, DO_HUMANO, strict=True))
RECURSOS = list(zip(["custom_attributes", "labels", "assignments"], CAMPOS, strict=True))


def todos_preservados(falso, nomes, **pedido):
    feitos = falso.corpos()
    for _ in range(2):
        saida = gravar(falso, **pedido)
        assert (saida.gravados, saida.preservados_do_humano) == ([], nomes)
    assert falso.corpos() == feitos


@pytest.mark.parametrize("antes_da_releitura", [True, False])
@pytest.mark.parametrize("voltou", [VAZIO, ANTIGO])
@pytest.mark.parametrize(("recurso", "campo"), RECURSOS)
def test_o_que_o_humano_desfez_apos_a_confirmacao_fica(
    falso, recurso, campo, voltou, antes_da_releitura
):
    chave, pedido, nome = campo
    humano, novos = {chave: voltou[chave]}, {pedido: PEDIDO[pedido]}
    if voltou is ANTIGO:
        gravar(falso, atributos={"ia_motivo": "rastreio"}, celula="sac")
    depois = humano if antes_da_releitura else {}
    perder_resposta(falso, recurso, rele=antes_da_releitura, depois=depois, confirma=True, **novos)
    falso.conversas[702] |= humano
    if recurso == "labels" and antes_da_releitura:
        assert gravar(falso, **novos).gravados == [nome]
    else:
        todos_preservados(falso, [nome], **novos)


def test_etiqueta_aceita_que_a_releitura_nao_mostra_e_tentada_de_novo(falso):
    falso.fixas[f"POST {CONVERSA}/labels"] = httpx.Response(200, text="{}")
    for _ in range(2):
        saida = gravar(falso, etiquetas=["email"])
        assert (saida.gravados, saida.preservados_do_humano) == ([], [])
    del falso.fixas[f"POST {CONVERSA}/labels"]
    saida = gravar(falso, etiquetas=["email"])
    assert (saida.gravados, saida.preservados_do_humano) == (["etiqueta:email"], [])
    assert [recurso for recurso, _ in falso.corpos()] == ["labels"] * 3


@pytest.mark.parametrize("voltou", [VAZIO, ANTIGO])
@pytest.mark.parametrize("no_meio", [{"atributos": {"ia_prioridade": "P0"}}, VISTO_NA_NOTA])
@pytest.mark.parametrize(("recurso", "campo"), RECURSOS)
def test_leitura_que_mostra_a_escrita_sem_resposta_a_confirma(
    falso, recurso, campo, no_meio, voltou
):
    chave, pedido, nome = campo
    novos = {pedido: PEDIDO[pedido]}
    if voltou is ANTIGO:
        gravar(falso, atributos={"ia_motivo": "rastreio"}, celula="sac")
    perder_resposta(falso, recurso, rele=False, **novos)
    gravar(falso, **no_meio)
    falso.conversas[702][chave] = voltou[chave]
    todos_preservados(falso, [nome], **novos)


def test_etiqueta_sem_resposta_que_nao_chegou_nao_conta_como_posta(falso):
    for etiqueta in ("email", "sms"):
        perder_resposta(falso, "labels", aplicou=False, rele=False, etiquetas=[etiqueta])
    for etiqueta in ("ia-sugeriu", "sms"):
        saida = gravar(falso, etiquetas=[etiqueta])
        assert (saida.gravados, saida.preservados_do_humano) == ([f"etiqueta:{etiqueta}"], [])
    falso.conversas[702]["labels"] = ["email"]
    gravar(falso, atributos={"ia_risco": 1})
    falso.conversas[702]["labels"] = []
    todos_preservados(falso, ["etiqueta:email", "etiqueta:sms"], etiquetas=["sms", "email"])


def test_valor_visto_e_pedido_de_novo_vale_mesmo_se_outro_campo_falha(falso):
    antigo, novo = {"ia_motivo": "rastreio"}, {"ia_motivo": "fraude"}
    gravar(falso, atributos=antigo)
    perder_resposta(falso, "custom_attributes", aplicou=False, rele=False, atributos=novo)
    perder_resposta(falso, "custom_attributes", atributos=antigo | {"ia_risco": 1})
    falso.conversas[702]["custom_attributes"] |= novo
    todos_preservados(falso, ["ia_motivo"], atributos={"ia_motivo": "saude"})


RESPOSTAS = {"{}": True, "[]": True, "null": False, "true": False, '"ok"': False, "oi": False}


@pytest.mark.parametrize("corpo", RESPOSTAS)
@pytest.mark.parametrize(("recurso", "campo"), RECURSOS)
def test_so_objeto_ou_lista_confirma_a_escrita(falso, recurso, campo, corpo):
    chave, pedido, nome = campo
    rota = f"POST {CONVERSA}/{recurso}"
    falso.conversas[702] |= VAZIO
    falso.fixas[rota] = httpx.Response(200, text=corpo)
    falha = pytest.raises(FalhaChatwoot, match="resposta_invalida")
    with nullcontext() if RESPOSTAS[corpo] and recurso != "custom_attributes" else falha:
        gravar(falso, **{pedido: PEDIDO[pedido]})
    del falso.fixas[rota]
    saida = gravar(falso, **{pedido: PEDIDO[pedido]})
    fica = RESPOSTAS[corpo] and recurso != "labels"
    assert (saida.preservados_do_humano if fica else saida.gravados) == [nome]
    assert (falso.conversas[702][chave] == VAZIO[chave]) is fica


def sem_prazo_depois_de(falso, monkeypatch, **campos):
    normal = falso.escrever
    with monkeypatch.context() as remendo:

        def escrever(caminho, corpo):
            remendo.setattr(Prazo, "restante", lambda _: 0.0)
            return normal(caminho, corpo)

        remendo.setattr(falso, "escrever", escrever)
        return gravar(falso, **campos)


@pytest.mark.parametrize("voltou", [VAZIO, ANTIGO])
@pytest.mark.parametrize("campo", CAMPOS)
def test_prazo_que_acaba_com_a_resposta_inteira_nao_perde_a_confirmacao(
    falso, monkeypatch, campo, voltou
):
    chave, pedido, nome = campo
    if voltou is ANTIGO:
        gravar(falso, atributos={"ia_motivo": "rastreio"}, celula="sac")
    with pytest.raises(FalhaChatwoot, match="tempo"):
        sem_prazo_depois_de(falso, monkeypatch, **{pedido: PEDIDO[pedido]})
    falso.conversas[702][chave] = voltou[chave]
    todos_preservados(falso, [nome], **{pedido: PEDIDO[pedido]})


def test_nota_confirmada_no_fim_do_prazo_nao_se_repete(falso, monkeypatch):
    saida = sem_prazo_depois_de(falso, monkeypatch, **VISTO_NA_NOTA)
    assert saida.gravados == ["nota_privada"]
    falso.mensagens[702].clear()
    assert gravar(falso, **VISTO_NA_NOTA).gravados == ["nota_privada"]
    assert notas(falso) == []


@pytest.mark.parametrize("campo", CAMPOS)
def test_conversa_protegida_na_releitura_nao_perde_o_que_foi_confirmado(falso, campo):
    chave, pedido, nome = campo
    normal = falso.escrever

    def escrever(caminho, corpo):
        normal(caminho, corpo)
        falso.conversas[702]["labels"] = ["humano"]
        return {}

    falso.escrever = escrever
    with pytest.raises(TravaChatwoot, match="conversa_protegida"):
        gravar(falso, **{pedido: PEDIDO[pedido]})
    falso.conversas[702] |= VAZIO
    todos_preservados(falso, [nome], **{pedido: PEDIDO[pedido]})
    assert falso.conversas[702][chave] == VAZIO[chave]


@pytest.mark.parametrize("visto", [OUTRO, {"etiquetas": ["email"]}, VISTO_NA_NOTA])
@pytest.mark.parametrize("volta", [ATHENA, VAZIO, ANTIGO])
def test_campo_corrigido_continua_do_humano_na_ida_e_volta(falso, visto, volta):
    gravar(falso, **PEDIDO)
    falso.conversas[702] |= com("garantia", [], None)
    gravar(falso, **visto)
    falso.conversas[702] |= volta
    todos_preservados(falso, DO_HUMANO, **OUTRO)
    assert gravar(falso, atributos={"ia_risco": 1}).gravados == ["ia_risco"]
    todos_preservados(falso, DO_HUMANO, **OUTRO)


def test_correcao_feita_durante_a_procura_da_nota_e_lembrada(falso):
    gravar(falso, **PEDIDO)
    perder_resposta(falso, "messages", aplicou=False, rele=False, **VISTO_NA_NOTA)
    normal = falso.dados
    durante(falso, f"{CONVERSA}/messages", **com("garantia", [], None))
    assert gravar(falso, **VISTO_NA_NOTA).gravados == ["nota_privada"]
    falso.dados = normal
    falso.conversas[702] |= ATHENA
    todos_preservados(falso, DO_HUMANO, **OUTRO)


def test_campo_preenchido_antes_da_athena_continua_do_humano_depois_de_limpo(falso):
    pedido = {"atributos": PEDIDO["atributos"], "celula": "retencao"}
    falso.conversas[702] |= ANTIGO
    for volta in (VAZIO, ATHENA, VAZIO):
        todos_preservados(falso, ["ia_motivo", "celula"], **pedido)
        falso.conversas[702] |= volta
    gravar(falso, etiquetas=["email"])
    todos_preservados(falso, ["ia_motivo", "celula"], **pedido)


def test_campo_que_a_athena_nunca_gravou_nem_pediu_nao_fica_preso(falso):
    falso.conversas[702] |= ANTIGO
    gravar(falso, etiquetas=["email"])
    falso.conversas[702] |= VAZIO
    assert gravar(falso, **PEDIDO).gravados == DO_HUMANO


@pytest.mark.parametrize("campo", CAMPOS)
def test_corrigir_um_campo_nao_prende_os_outros(falso, campo):
    chave, _, nome = campo
    gravar(falso, **PEDIDO)
    falso.conversas[702][chave] = com("garantia", [], None)[chave]
    for pedido in (OUTRO, PEDIDO):
        saida = gravar(falso, **pedido)
        assert saida.gravados == [outro for outro in DO_HUMANO if outro != nome]
        assert saida.preservados_do_humano == [nome]


@pytest.mark.parametrize("confirma", [True, False])
@pytest.mark.parametrize(("recurso", "campo"), RECURSOS)
def test_correcao_vista_na_releitura_e_lembrada(falso, recurso, campo, confirma):
    novos = {"atributos": {"ia_risco": 2}, "etiquetas": ["email"], "celula": "sac"}[campo[1]]
    gravar(falso, **PEDIDO)
    perder_resposta(
        falso,
        recurso,
        depois=com("garantia", [], None),
        confirma=confirma,
        **{campo[1]: novos},
    )
    falso.conversas[702] |= ATHENA
    todos_preservados(falso, DO_HUMANO, **OUTRO)


def test_releitura_com_o_time_certo_lembra_a_correcao_de_outro_campo(falso):
    gravar(falso, **PEDIDO)
    perder_resposta(falso, "assignments", depois=com("garantia", [], 3), celula="sac")
    falso.conversas[702] |= com("fraude", ["sms"], 3)
    saida = gravar(falso, **OUTRO)
    assert saida.gravados == ["celula"]
    assert saida.preservados_do_humano == ["ia_motivo", "etiqueta:sms"]


def test_valor_confirmado_que_volta_com_outro_tipo_nao_libera_o_anterior(falso):
    gravar(falso, atributos={"ia_risco": 1})
    lido = {"custom_attributes": {"ia_risco": "2"}}
    perder_resposta(
        falso, "custom_attributes", depois=lido, confirma=True, atributos={"ia_risco": 2}
    )
    falso.conversas[702]["custom_attributes"] = {"ia_risco": 1}
    todos_preservados(falso, ["ia_risco"], atributos={"ia_risco": 3})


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
        ({"nota_privada": "fale com ana@exemplo.com"}, "dado_pessoal"),
        ({"nota_privada": " "}, "nota_invalida"),
        ({"mensagem_id": None}, "nota_sem_mensagem"),
    ],
)
def test_um_campo_recusado_barra_tudo_antes_de_qualquer_pedido(falso, campos, motivo):
    with pytest.raises(TravaChatwoot, match=motivo):
        gravar(falso, **COMPLETA | campos)
    assert falso.pedidos == []


def test_etiqueta_e_time_recusados_nao_derrubam_os_atributos_nem_a_nota(falso):
    falso.fixas[f"POST {CONVERSA}/labels"] = httpx.Response(422)
    saida = gravar(falso, **COMPLETA | {"celula": "bko"})
    assert saida.gravados == ["ia_motivo", "ia_risco", "nota_privada"]
    avisos = [
        "**📋 Classificação**",
        "- **Time:** não atribuído; falta um time válido para esta célula na configuração",
        "",
        "**📌 Atenção**",
        "- etiquetas não confirmadas pelo Chatwoot: ia-sugeriu",
    ]
    assert notas(falso) == ["\n".join([NOTA, "", *avisos])]


def test_so_chatwoot_gravar_usa_o_cliente_de_escrita():
    usam = [a for a in PACOTE.rglob("*.py") if "ClienteEscrita" in a.read_text(encoding="utf-8")]
    assert sorted(a.name for a in usam) == ["escrita.py", "gravar.py"]
