from decimal import Decimal

import pytest

from athena.agentes import regras
from athena.agentes.modelos import Irritacao, Rascunho, SaidaPedido
from athena.ferramentas.contratos import Canal, Classificacao, Confianca, Oferta, SaidaChecagem
from tests.test_modelos_fluxo import FICHA, PEDIDO


def ajustar(modelo, **campos):
    return modelo.model_copy(update=campos)


ACHADO = SaidaPedido(situacao="encontrado", pedidos=[PEDIDO], ficha=FICHA)
ESTORNADA = ajustar(FICHA, desfecho="estorno_parcial")
OFERTA = Oferta(percentual="0.05", valor_usd="4.50", base_usd="90")
TEXTO = Rascunho(texto="Dear customer, we can help.")
APROVADA = SaidaChecagem(aprovada=True)
REPROVADA = SaidaChecagem(aprovada=False, problemas=["valor US$ 77.00 sem origem"])


def classe(motivo="arrependimento", confianca=Confianca.ALTA):
    alta = confianca == Confianca.ALTA
    return Classificacao(
        motivo=motivo if alta else None,
        provavel=None if alta or confianca == Confianca.INDEFINIDO else motivo,
        confianca=confianca,
        versao_catalogo="v3.4",
    )


def irritacao(valor, confianca=Confianca.ALTA):
    return Irritacao(irritacao=valor, confianca=confianca)


def avaliacao(motivo="arrependimento", medida=None):
    return regras.avaliar(classe(motivo), FICHA, medida or irritacao(2), 1)


def caso(**campos):
    base = {"classificacao": classe(), "pedido": ACHADO, "avaliacao": avaliacao()}
    base |= {"oferta": OFERTA, "rascunho": TEXTO, "checagem": APROVADA}
    return regras.Caso(**base | campos)


@pytest.mark.parametrize(
    ("medida", "lida", "irritado"),
    [
        (irritacao(4), 4, True),
        (irritacao(3), 3, False),
        (irritacao(5, Confianca.A_CONFIRMAR), 5, False),
        (irritacao(5, Confianca.INDEFINIDO), None, False),
        (irritacao(None, Confianca.INDEFINIDO), None, False),
    ],
)
def test_so_irritacao_com_confianca_alta_muda_a_oferta(medida, lida, irritado):
    saida = avaliacao(medida=medida)
    oferta = regras.escolher_oferta(classe(), saida, FICHA, 0).oferta

    assert (saida.irritacao, saida.irritado) == (lida, irritado)
    assert oferta.percentual == Decimal("0.15" if irritado else "0.05")


@pytest.mark.parametrize(
    ("classificacao", "ficha", "razao"),
    [
        (classe("entrega_pedido"), None, "sem_ficha"),
        (classe("entrega_pedido"), FICHA, "motivo"),
        (classe(confianca=Confianca.A_CONFIRMAR), FICHA, "motivo"),
        (classe("entrega_pedido"), ESTORNADA, "motivo"),
        (ajustar(classe(), motivo="", provavel="arrependimento"), FICHA, "motivo"),
        (classe(), ESTORNADA, "ja_estornado"),
        (classe(), ajustar(FICHA, desfecho="disputa"), "ja_estornado"),
    ],
)
def test_oferta_so_com_ficha_motivo_de_retencao_e_sem_estorno(classificacao, ficha, razao):
    saida = regras.avaliar(classificacao, ficha, irritacao(2), 1)

    assert regras.escolher_oferta(classificacao, saida, ficha, 0).sem_oferta == razao


def test_conferencia_soma_os_problemas_do_redator_e_da_regra():
    rascunho = Rascunho(texto="We can refund US$ 77.00.", problemas=["saudação ausente"])

    saida = regras.conferir(rascunho, Canal.EMAIL, OFERTA, FICHA)

    esperado = (False, "saudação ausente", 2)
    assert (saida.aprovada, saida.problemas[0], len(saida.problemas)) == esperado
    assert regras.conferir(TEXTO, Canal.EMAIL, OFERTA, FICHA).aprovada
    assert not regras.conferir(Rascunho(sem_texto="falta_dado"), Canal.EMAIL, None, None).aprovada


def achado(**campos):
    return {"pedido": ajustar(ACHADO, pedidos=[PEDIDO, ajustar(PEDIDO, **campos)])}


SEM_PEDIDO = ("sem_chave", "sem_grupo_na_janela")
DO_GRUPO = ajustar(PEDIDO, codigo="B2", codigos_do_grupo=[PEDIDO.codigo])
OUTRA_FICHA = [ajustar(FICHA, codigo="ZZ99"), ajustar(FICHA, plataforma="outra")]


@pytest.mark.parametrize(
    ("mudanca", "motivo"),
    [
        ({}, "ok"),
        ({"classificacao": classe("saude", Confianca.A_CONFIRMAR)}, "so_humano"),
        ({"classificacao": ajustar(classe(), provavel="saude")}, "so_humano"),
        ({"rascunho": Rascunho(sem_texto="so_humano"), "checagem": REPROVADA}, "so_humano"),
        ({"rascunho": Rascunho(sem_texto="reprovado")}, "checagem"),
        *(({"classificacao": classe(nome)}, "sem_confianca") for nome in (None, "", "Saúde")),
        *(({"oferta": ajustar(OFERTA, valor_usd=Decimal(v))}, "oferta") for v in ("0", "-4.50")),
        ({"pedido": SaidaPedido(situacao="indisponivel")}, "pedido"),
        *(({"pedido": SaidaPedido(situacao=situacao)}, "ok") for situacao in SEM_PEDIDO),
        *((achado(como_achou=como), "pedido") for como in ("codigo", "ia")),
        (achado(codigo_incerto=True), "pedido"),
        (achado(como_achou="corrigido"), "ok"),
        ({"pedido": ajustar(ACHADO, pedidos=[DO_GRUPO])}, "ok"),
        *(({"pedido": ajustar(ACHADO, ficha=ficha)}, "pedido") for ficha in OUTRA_FICHA),
    ],
)
def test_so_sugere_quando_nada_pede_uma_pessoa(mudanca, motivo):
    decisao = regras.decidir(caso(**mudanca))

    assert decisao.motivo == motivo
    assert decisao.acao == ("sugerida" if motivo == "ok" else "devolvida_humano")


def test_a_primeira_razao_da_ordem_vence():
    campos = {}
    for motivo, mudanca in (
        ("pedido", {"pedido": SaidaPedido(situacao="ambiguo")}),
        ("oferta", {"oferta": ajustar(OFERTA, precisa_humano=True)}),
        ("sem_confianca", {"classificacao": classe(confianca=Confianca.A_CONFIRMAR)}),
        ("checagem", {"checagem": REPROVADA}),
        ("falta_dado", {"rascunho": Rascunho(sem_texto="falta_dado")}),
        ("so_humano", {"classificacao": classe("saude")}),
    ):
        campos |= mudanca
        assert regras.decidir(caso(**campos)).motivo == motivo
