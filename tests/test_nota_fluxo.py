from decimal import Decimal

import pytest

from athena.agentes.modelos import Decisao, Rascunho, SaidaPedido
from athena.agentes.nota import PEDIDO as SITUACOES
from athena.agentes.nota import RAZAO, montar_nota
from athena.agentes.regras import decidir
from athena.ferramentas.contratos import Confianca
from tests.test_modelos_fluxo import PEDIDO
from tests.test_regras_fluxo import ACHADO, OFERTA, REPROVADA, ajustar, caso, classe

TITULO = "🧠 **Classificação inicial · Athena**"
PRIORIDADE = "P3 — prioridade baixa, sem urgência (sem ler: ameaça de disputa, irritação subindo)"
SUGESTAO = f"""{TITULO}

**📦 Pedido**
- **Situação:** encontrado
- `AB12CD34` — BuyGoods, cobrado US$ 100.00, sem estorno, garantia até 28/11/2026
- **Oferta:** 5%, US$ 4.50

**📋 Classificação**
- **Motivo:** Arrependimento (motivo pessoal) (confirmado)
- **Prioridade:** {PRIORIDADE}

**💬 Resposta sugerida**
> Dear customer, we can help."""
SEM_LEITURA = "- **Motivo:** o agente não classificou esta conversa"
PENDENCIAS = "**📌 Pendências**"


def nota(motivo=None, completa=True, **campos):
    montado = caso(**campos)
    decisao = Decisao(acao="devolvida_humano", motivo=motivo) if motivo else decidir(montado)
    return montar_nota(montado, decisao, completa)


def test_nota_da_sugestao_traz_o_texto_e_o_codigo_do_pedido():
    assert nota() == SUGESTAO
    assert f"\n- `{PEDIDO.codigo}` — " in nota()


@pytest.mark.parametrize(
    ("campos", "razao", "com_texto"),
    [
        ({"classificacao": classe("saude")}, "so_humano", True),
        ({"rascunho": Rascunho(sem_texto="falta_dado")}, "falta_dado", False),
        ({"checagem": REPROVADA}, "checagem", False),
        ({"classificacao": classe("ruido", Confianca.A_CONFIRMAR)}, "sem_confianca", True),
        ({"oferta": ajustar(OFERTA, precisa_humano=True)}, "oferta", True),
        ({"oferta": ajustar(OFERTA, valor_usd=Decimal("0"))}, "oferta", True),
        ({"pedido": SaidaPedido(situacao="indisponivel")}, "pedido", True),
    ],
)
def test_caso_para_revisar_diz_a_razao_e_so_traz_texto_aprovado(campos, razao, com_texto):
    texto = nota(**campos)

    assert texto.startswith(f"{TITULO}\n\n")
    assert f"\n\n{PENDENCIAS}\n- {RAZAO[razao]}" in texto
    assert ("\n\n**💬 Resposta sugerida**\n> Dear customer" in texto) == com_texto
    assert ", precisa de uma pessoa" not in texto
    assert texto.count("\n- **Oferta:** 5%") == 1


@pytest.mark.parametrize(
    ("lida", "linha"),
    [
        (classe(), "- **Motivo:** Arrependimento (motivo pessoal) (confirmado)"),
        (classe("ruido", Confianca.A_CONFIRMAR), "- **Motivo provável:** Ruído / Não é cliente"),
        (classe("inventado"), "- **Motivo:** inventado"),
        (classe(confianca=Confianca.INDEFINIDO), SEM_LEITURA),
        (classe(None), SEM_LEITURA),
    ],
)
def test_motivo_so_sai_confirmado_quando_a_leitura_e_certa(lida, linha):
    assert nota(classificacao=lida).splitlines()[8] == linha


def test_falta_sai_em_uma_linha_e_a_conferencia_so_com_o_aviso():
    falta = Rascunho(sem_texto="falta_dado", falta="qual é\n\n o produto")
    assert nota(rascunho=falta).endswith("\n- qual é o produto")
    assert nota(checagem=REPROVADA).endswith("**\n- não aprovado na conferência")
    vazia = Rascunho(sem_texto="falta_dado", falta=" ")
    assert nota(rascunho=vazia).endswith(RAZAO["falta_dado"])


def test_nota_cortada_guarda_a_razao_e_tira_o_que_veio_de_fora():
    for texto in (nota(completa=False), nota(completa=False, checagem=REPROVADA)):
        assert texto.endswith("\n- a nota completa foi recusada, e parte dela ficou de fora")
        assert "Dear customer" not in texto
        assert "77.00" not in texto
    assert RAZAO["checagem"] in texto


def test_texto_reprovado_nao_entra_nem_com_outra_razao():
    assert "Dear customer" not in nota("pedido", checagem=REPROVADA)
    assert "Dear customer" not in nota("so_humano", checagem=REPROVADA)


def test_pendencia_do_pedido_sai_com_o_texto_e_o_aviso():
    aviso = "o pedido AB12 está no nome de outra pessoa."
    texto = nota(rascunho=Rascunho(texto="Dear customer, we can help.", falta=aviso))

    assert f"- {RAZAO['aviso']}\n- {aviso}\n\n**💬 Resposta sugerida**\n> Dear" in texto
    assert texto.endswith("> Dear customer, we can help.")


def test_texto_sugerido_sai_como_citacao_em_todas_as_linhas():
    texto = nota(rascunho=Rascunho(texto="Dear customer.\n\nWe can help.\nHelena Prado\n"))

    assert texto.endswith("\n> Dear customer.\n>\n> We can help.\n> Helena Prado")


def test_aviso_sai_tambem_quando_a_conferencia_reprova():
    aviso = "o pedido AB12 está no nome de outra pessoa."
    reprovado = nota(rascunho=Rascunho(sem_texto="reprovado", falta=aviso))
    com_texto = nota(rascunho=Rascunho(texto="Dear customer.", falta=aviso), checagem=REPROVADA)

    assert reprovado.endswith(f"**\n- {RAZAO['checagem']}\n- {aviso}")
    assert com_texto.endswith(f"**\n- {RAZAO['checagem']}\n- {aviso}")


def test_pedido_duvidoso_ou_com_leitura_que_falhou_aparece_mesmo_quando_a_razao_e_outra():
    achado = ajustar(ACHADO, pedidos=[ajustar(PEDIDO, como_achou="ia")])
    texto = nota(classificacao=classe("ruido", Confianca.A_CONFIRMAR), pedido=achado)
    assert "\n- **Situação:** encontrado, a confirmar\n" in texto
    faltou = ajustar(ACHADO, nao_consultados=["ficha", "rastreio"])
    assert "\n- **Situação:** encontrado; não consultado: ficha, rastreio\n" in nota(pedido=faltou)


def test_duvida_que_nao_e_a_razao_da_atencao_fica_na_linha_do_dado():
    lida = classe("ruido", Confianca.A_CONFIRMAR)
    humana = ajustar(OFERTA, precisa_humano=True)
    texto = nota(classificacao=lida, oferta=humana, checagem=REPROVADA)

    assert "\n- **Motivo provável:** Ruído / Não é cliente (a confirmar)\n" in texto
    assert "\n- **Oferta:** 5%, US$ 4.50, precisa de uma pessoa\n" in texto
    assert texto.endswith(f"\n\n{PENDENCIAS}\n- {RAZAO['checagem']}")


def test_cada_situacao_do_pedido_tem_frase_e_sem_oferta_nao_ha_linha():
    assert SITUACOES["sem_chave"] == "não encontrado"
    for situacao, frase in SITUACOES.items():
        pedido = ACHADO if situacao == "encontrado" else SaidaPedido(situacao=situacao)
        texto = nota(pedido=pedido, oferta=None)
        assert f"\n- **Situação:** {frase}" in texto
        assert "Oferta:" not in texto
