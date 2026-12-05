from datetime import UTC, datetime, timedelta

import pytest

from athena.agentes.duplicado import conversa_original
from athena.agentes.modelos import GravacaoIncerta, GravacaoRecusada
from athena.ferramentas.chatwoot.modelos import Conversa
from athena.ferramentas.contratos import SaidaGravacao
from tests.chatwoot_falso import conversa
from tests.fluxo_falso import entrada, mensagem
from tests.portas_falsas import PortasFalsas
from tests.test_fluxo import atravessar

LINK = "https://chat.exemplo.com/app/accounts/1/conversations/70"
AGORA = datetime(2026, 12, 4, 12, tzinfo=UTC)


def do_contato(numero, horas, status="open"):
    criada = int((AGORA - timedelta(hours=horas)).timestamp())
    return Conversa.model_validate(conversa(numero, created_at=criada, status=status))


def test_original_e_outra_conversa_do_contato_aberta_ou_de_ate_24_horas_sem_olhar_o_texto():
    nova = do_contato(80, 0)

    assert conversa_original(nova, [nova]) is None
    assert conversa_original(nova, [nova, do_contato(60, 72)]) == 60
    assert conversa_original(nova, [nova, do_contato(60, 72, "resolved")]) is None
    assert conversa_original(nova, [nova, do_contato(70, 3, "resolved")]) == 70
    assert conversa_original(nova, [do_contato(70, 3), do_contato(60, 30), nova]) == 60
    assert conversa_original(do_contato(70, 3), [nova, do_contato(70, 3)]) is None


def test_conversa_duplicada_para_na_guarda_com_etiqueta_e_link_da_original():
    falsas = PortasFalsas(original=(70, LINK))
    resultado, trilha, _ = atravessar(falsas, entrada(original=70))

    assert (resultado, trilha.resumo) == ("barrada", [("guarda", "barrada_flood")])
    dados = trilha[0].completo()
    assert (dados["motivo"], dados["original"]) == ("conversa_duplicada", 70)
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.etiquetas, aviso.atributos, aviso.resolver) == (["duplicado"], {}, True)
    assert (aviso.conversa_id, aviso.mensagem_id) == (77, 900)
    assert aviso.nota_privada.startswith("🧠 **Classificação Athena**\n\n**🔁 Conversa duplicada**")
    assert f"\n- **Conversa original:** {LINK}\n\n**📌 Atenção**\n- " in aviso.nota_privada
    assert falsas.pedidos["classificar"] == []


def test_duplicada_de_contato_em_rajada_leva_o_p0_para_a_original():
    gravou = [SaidaGravacao(gravados=["ia_prioridade"]), SaidaGravacao(gravados=["nota_privada"])]
    falsas = PortasFalsas(original=(70, LINK), em_rajada=True, gravar=gravou)
    assert atravessar(falsas, entrada(original=70))[0] == "barrada"

    original, aviso = falsas.pedidos["gravar"]
    p0 = {"ia_prioridade": "P0"}
    assert (original.conversa_id, original.atributos, original.leitura) == (70, p0, p0)
    assert (aviso.conversa_id, aviso.atributos, aviso.etiquetas) == (77, {}, ["duplicado"])
    assert "P0 na conversa original" in aviso.nota_privada


@pytest.mark.parametrize(
    "original",
    [
        SaidaGravacao(gravados=[]),
        SaidaGravacao(gravados=[], preservados_do_humano=["ia_prioridade"]),
        GravacaoRecusada(),
        GravacaoIncerta(),
    ],
)
def test_p0_fica_na_barrada_quando_a_original_nao_aceita_a_prioridade(original):
    gravou = [original, SaidaGravacao(gravados=["nota_privada"])]
    falsas = PortasFalsas(original=(70, LINK), em_rajada=True, gravar=gravou)
    assert atravessar(falsas, entrada(original=70))[0] == "barrada"

    _, aviso = falsas.pedidos["gravar"]
    assert (aviso.conversa_id, aviso.atributos) == (77, {"ia_prioridade": "P0"})
    assert "- **Prioridade:** P0, para uma pessoa" in aviso.nota_privada
    assert "na conversa original" not in aviso.nota_privada


def test_contato_em_rajada_aparece_como_p0_com_nota_para_uma_pessoa():
    falsas = PortasFalsas(em_rajada=True)
    resultado, trilha, _ = atravessar(falsas)

    assert (resultado, trilha[0].completo()["motivo"]) == ("barrada", "rajada_contato")
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.atributos, aviso.etiquetas) == ({"ia_prioridade": "P0"}, [])
    assert "\n\n**🚨 Contato em rajada**\n" in aviso.nota_privada
    assert aviso.resolver is False
    assert falsas.pedidos["classificar"] == []

    seguinte = entrada(recentes=[mensagem("outra frase", minutos=30)])
    assert atravessar(falsas, seguinte)[0] == "barrada"
    assert len(falsas.pedidos["gravar"]) == 1


def test_p0_da_rajada_na_conversa_nao_cai_numa_passada_seguinte():
    comum = atravessar()[2].pedidos["gravar"][0]
    assert comum.atributos["ia_prioridade"] != "P0"

    falsas = PortasFalsas(lidos={"ia_prioridade": "P0"})
    gravacao = atravessar(falsas)[2].pedidos["gravar"][0]
    assert (gravacao.atributos["ia_prioridade"], gravacao.leitura["ia_prioridade"]) == ("P0", "P0")
    assert "**Prioridade:** P0" in gravacao.nota_privada
