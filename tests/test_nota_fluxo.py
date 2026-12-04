import pytest

from athena.agentes.modelos import Decisao, Rascunho
from athena.agentes.nota import CONFIRA, SEM_TEXTO, montar_atributos, montar_leitura, montar_nota
from athena.agentes.regras import decidir
from athena.ferramentas.contratos import Confianca
from tests.test_regras_fluxo import REPROVADA, caso, classe

SEM_LEITURA = "- **Motivo:** o agente não classificou esta conversa"
CABECA = "**💬 Resposta sugerida**\n"
BLOCO = f"\n{CABECA}```\nDear customer, we can help.\n```"


def nota(motivo=None, completa=True, **campos):
    montado = caso(**campos)
    decisao = Decisao(acao="devolvida_humano", motivo=motivo) if motivo else decidir(montado)
    return montar_nota(montado, decisao, completa)


def test_nota_traz_titulo_pedido_classificacao_e_resposta_em_bloco():
    texto = nota()

    assert texto.startswith("🧠 **Classificação inicial · Athena**\n\n**📦 Pedido**\n")
    assert "\n- **Prioridade:** 3 — baixa, sem urgência" in texto
    assert texto.endswith(BLOCO)


def test_texto_reprovado_sai_com_o_aviso_de_conferir_antes_de_enviar():
    texto = nota(checagem=REPROVADA)

    aviso = f"{CONFIRA} valor US$ 77.00 sem origem."
    assert f"{CABECA}{aviso}\n```\nDear customer" in texto


def test_sem_texto_diz_o_porque():
    texto = nota(rascunho=Rascunho(sem_texto="falta_dado"))

    porque = SEM_TEXTO["falta_dado"]
    assert texto.endswith(f"- a Athena não sugeriu resposta desta vez ({porque})")


def test_nota_cortada_nao_traz_o_texto():
    assert "Dear customer" not in nota(completa=False)


@pytest.mark.parametrize(
    ("lida", "linha"),
    [
        (classe(), "- **Motivo:** Arrependimento (motivo pessoal) (confirmado)"),
        (classe("ruido", Confianca.A_CONFIRMAR), "- **Motivo provável:** Ruído / Não é cliente"),
        (classe(confianca=Confianca.INDEFINIDO), SEM_LEITURA),
        (classe(None), SEM_LEITURA),
    ],
)
def test_linha_do_motivo_segue_a_faixa_de_confianca(lida, linha):
    assert linha in nota(classificacao=lida).splitlines()


def test_motivo_incerto_fica_fora_do_atributo_e_so_na_leitura():
    incerto = caso(classificacao=classe("ruido", Confianca.A_CONFIRMAR))

    assert montar_atributos(incerto)["ia_motivo"] is None
    assert montar_leitura(incerto)["ia_motivo"] == "ruido"
    assert montar_atributos(caso())["ia_motivo"] == "arrependimento"
