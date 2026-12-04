from datetime import timedelta
from decimal import Decimal

import pytest

from athena.agentes import regras
from athena.agentes.modelos import Irritacao, Rascunho, SaidaPedido
from athena.agentes.nota import montar_nota
from athena.ferramentas.contratos import (
    Canal,
    Celula,
    Classificacao,
    Confianca,
    Oferta,
    SaidaCelula,
    SaidaChecagem,
)
from athena.ferramentas.regras import definir_celula
from tests.fluxo_falso import AGORA, fala
from tests.test_modelos_fluxo import FICHA, PEDIDO


def ajustar(modelo, **campos):
    return modelo.model_copy(update=campos)


DIA = AGORA.date()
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


def irritacao(valor, confianca=Confianca.ALTA, celula=None):
    lida = SaidaCelula(celula=celula, confianca=Confianca.ALTA) if celula else SaidaCelula()
    return Irritacao(irritacao=valor, confianca=confianca, celula=lida)


def avaliacao(motivo="arrependimento", medida=None):
    medida = medida or irritacao(2, celula=definir_celula(motivo))
    return regras.avaliar(classe(motivo), FICHA, medida, 1)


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
    oferta = regras.escolher_oferta(classe(), saida, FICHA, 0, DIA).oferta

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

    assert regras.escolher_oferta(classificacao, saida, ficha, 0, DIA).sem_oferta == razao


@pytest.mark.parametrize(
    ("fim", "humano"), [(DIA, False), (DIA - timedelta(days=1), True), (None, True)]
)
def test_oferta_fora_da_garantia_e_de_uma_pessoa(fim, humano):
    ficha = ajustar(FICHA, garantia_ate=fim)
    oferta = regras.escolher_oferta(classe(), avaliacao(), ficha, 0, DIA).oferta

    assert oferta.precisa_humano is humano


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
        ({"rascunho": Rascunho(texto="Hi.", falta="pedido de outra pessoa")}, "aviso"),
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


@pytest.mark.parametrize(
    ("texto", "incerto"),
    [
        ("Cancel my order please", False),
        ("Cancel #ab12cd34-B001, tracking 1z23AB45", False),
        ("Cancel order G1234567", False),
        ("Cancel order BB22CC33", False),
        ("Cancel CD34EF56", True),
        ("I got AB12CD34, cancel CD34EF56", True),
        ("On Monday, Ana wrote:\n> order CD34EF56", False),
    ],
)
def test_codigo_que_nao_e_do_pedido_achado_vai_para_uma_pessoa(texto, incerto):
    do_grupo = ajustar(PEDIDO, grupo="G1234567", codigos_do_grupo=["BB22CC33"])
    envio = {"codigo_rastreio": "1Z23AB45"}
    achado = SaidaPedido(situacao="encontrado", pedidos=[do_grupo], rastreios=[envio])
    citados = regras.codigos_citados([fala(texto), fala("order ZZ99ZZ99", autor="agente")])

    pronto = caso(pedido=achado, citados=citados)
    decisao = regras.decidir(pronto)

    assert decisao.motivo == ("pedido" if incerto else "ok")
    assert ("US$ 4.50, precisa de uma pessoa" in montar_nota(pronto, decisao)) is incerto
    assert not regras.pedido_incerto(SaidaPedido(situacao="sem_chave"), citados)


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


@pytest.mark.parametrize(
    ("lido", "da_conversa", "fica"),
    [
        (Celula.SAC, classe("arrependimento"), Celula.RETENCAO),
        (Celula.SAC, classe("arrependimento", Confianca.A_CONFIRMAR), Celula.SAC),
        (Celula.RETENCAO, classe("acompanhamento_reembolso"), Celula.BKO),
    ],
)
def test_celula_lida_em_mensagem_seguinte_nao_rebaixa_a_conversa(lido, da_conversa, fica):
    duvida = classe("acompanhamento_reembolso", Confianca.A_CONFIRMAR)
    alta = Irritacao(irritacao=2, confianca=Confianca.ALTA)
    assert regras.avaliar(duvida, FICHA, alta, 1, gravada=Celula.BKO).risco.celula == Celula.BKO
    lida = SaidaCelula(celula=lido, confianca=Confianca.ALTA, seguinte=True)
    medida = Irritacao(irritacao=2, confianca=Confianca.ALTA, celula=lida)
    saida = regras.avaliar(da_conversa, FICHA, medida, 1)
    assert (saida.risco.celula, saida.celula_lida) == (fica, False)
