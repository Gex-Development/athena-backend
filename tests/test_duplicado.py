from datetime import UTC, datetime

from sqlalchemy import text

from athena.agentes.duplicado import assinar, conversa_original
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.ferramentas.chatwoot import avisos
from tests import test_eventos
from tests.fluxo_falso import entrada, mensagem
from tests.portas_falsas import PortasFalsas
from tests.test_fluxo import atravessar

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
LINK = "https://chat.exemplo.com/app/accounts/1/conversations/70"
ASSINATURA = assinar("Where is my order", "I want my order")
ATRASAR = text(
    "UPDATE athena.eventos SET em_utc = now() - make_interval(hours => :horas) "
    "WHERE id = (SELECT max(id) FROM athena.eventos)"
)


def ver(engine, conversa_id, assinatura=ASSINATURA, contato=12, horas=1):
    medicao = Medicao(
        passo=Passo.GUARDA, versao_catalogo="v1", conversa_id=conversa_id, contato_id=contato
    )
    medicao.dados = {"assinatura": assinatura}
    gravar_medicao(engine, medicao)
    with engine.begin() as conexao:
        conexao.execute(ATRASAR, {"horas": horas})


def test_assinatura_junta_assunto_e_primeira_mensagem_sem_digito():
    assert assinar(" where is  MY order ", "I want\nmy order") == ASSINATURA
    assert assinar("Where is my order", "I want my refund") != ASSINATURA
    assert assinar("Refund", "I want my order") != ASSINATURA
    assert (assinar("Where is my order", " "), ASSINATURA.isalpha()) == (None, True)


def test_conversa_duplicada_para_na_guarda_com_etiqueta_e_link_da_original():
    falsas = PortasFalsas(original=(70, LINK))
    resultado, trilha, _ = atravessar(falsas, entrada(assinatura=ASSINATURA))

    assert (resultado, trilha.resumo) == ("barrada", [("guarda", "barrada_flood")])
    dados = trilha[0].completo()
    assert (dados["motivo"], dados["original"]) == ("conversa_duplicada", 70)
    assert dados["assinatura"] == ASSINATURA
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.etiquetas, aviso.atributos, aviso.resolver) == (["duplicado"], {}, True)
    assert (aviso.conversa_id, aviso.mensagem_id) == (77, 900)
    assert aviso.nota_privada.startswith(f"{avisos.TITULO_DA_BARRADA}\n\n**🔁 Conversa duplicada**")
    assert f"\n- **Conversa original:** {LINK}\n\n**📌 Pendências**\n- " in aviso.nota_privada
    assert falsas.pedidos["classificar"] == []


def test_contato_em_rajada_aparece_como_p0_com_nota_para_uma_pessoa():
    falsas = PortasFalsas(em_rajada=True)
    resultado, trilha, _ = atravessar(falsas)

    assert (resultado, trilha[0].completo()["motivo"]) == ("barrada", "rajada_contato")
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.atributos, aviso.etiquetas) == ({"ia_prioridade": "P0"}, [])
    assert "\n\n**🚨 Contato em rajada**\n" in aviso.nota_privada
    assert aviso.resolver is False
    assert falsas.pedidos["classificar"] == falsas.pedidos["original"] == []

    seguinte = entrada(recentes=[mensagem("outra frase", minutos=30)])
    assert atravessar(falsas, seguinte)[0] == "barrada"
    assert len(falsas.pedidos["gravar"]) == 1


def test_conversa_que_passa_deixa_a_assinatura_na_trilha():
    _, trilha, falsas = atravessar(conversa=entrada(assinatura=ASSINATURA))

    assert trilha[0].completo()["assinatura"] == ASSINATURA
    assert len(falsas.pedidos["original"]) == 1


@precisa_banco
def test_acha_a_conversa_mais_antiga_do_contato_com_a_mesma_assinatura_em_24_horas(engine):
    agora = datetime.now(UTC)
    ver(engine, 60, horas=30)
    ver(engine, 70)
    ver(engine, 71)
    ver(engine, 72, assinatura=assinar("Refund", "I want my order"))
    ver(engine, 73, contato=99)
    ver(engine, 90)

    def original(conversa_id, assinatura=ASSINATURA):
        atual = mensagem(conversa=conversa_id).model_copy(update={"recebida_em": agora})
        return conversa_original(engine, entrada(mensagem=atual, assinatura=assinatura))

    assert (original(77), original(71), original(70)) == (70, None, None)
    assert original(77, assinar("Refund", "x")) is None
    igual = assinar("Refund", "x")
    assert (original(75, igual), original(77, igual)) == (77, None)
