from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import process_time

import pytest

from athena.ferramentas.contratos import (
    Classificacao,
    EntradaChecagem,
    EntradaFlood,
    EntradaGravacao,
    EntradaOferta,
    EntradaRisco,
    FichaPedido,
    Mensagem,
)
from athena.ferramentas.regras import (
    calcular_risco,
    checar_resposta,
    definir_celula,
    definir_oferta,
    guarda_flood,
    planejar_gravacao_chatwoot,
    valores_em_dolar,
)

AGORA = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def msg(texto, segundos_atras=0, contato=1):
    return Mensagem(
        conversa_id=10,
        contato_id=contato,
        texto=texto,
        recebida_em=AGORA - timedelta(seconds=segundos_atras),
    )


def ficha(desfecho="sem_estorno", cobrado="364.66", estornado="0"):
    return FichaPedido(
        codigo="A2KZ8KVJ",
        plataforma="buygoods",
        valor_sem_taxas_usd=Decimal("348.00"),
        valor_cobrado_usd=Decimal(cobrado),
        estornado_usd=Decimal(estornado),
        desfecho=desfecho,
    )


def test_flood_barra_duplicada_e_rajada_e_deixa_passar_o_normal():
    assert guarda_flood(EntradaFlood(mensagem=msg("Oi")), [msg("oi ", 120)]).motivo == "duplicada"
    rajada = [msg(f"m{i}", i * 5) for i in range(1, 5)]
    assert guarda_flood(EntradaFlood(mensagem=msg("nova")), rajada).motivo == "rajada"
    outros = [msg("oi", 30, contato=2), msg("antiga", 3600)]
    assert guarda_flood(EntradaFlood(mensagem=msg("oi")), outros).barrada is False


def risco(motivo="entrega_pedido", irritacao=1, **fatos):
    classificacao = Classificacao(motivo=motivo, confianca="alta", versao_catalogo="v3.4")
    return calcular_risco(EntradaRisco(classificacao=classificacao, irritacao=irritacao, **fatos))


def test_celula_sai_do_motivo_e_o_motivo_nao_soma_no_risco():
    calmo = risco()
    assert (calmo.score, calmo.prioridade, calmo.celula) == (0.0, "P3", "sac")
    assert risco("arrependimento", irritacao=3).celula == "retencao"
    assert risco("acompanhamento_reembolso").celula == "bko"
    assert risco("compra_nao_reconhecida").score == risco("saude").score == 0.0


SEM_SINAL = {"ameaca_disputa": False, "irritacao_subindo": False, "minutos_sem_resposta": 15}
TODOS = {"ameaca_disputa": True, "irritacao_subindo": True, "minutos_sem_resposta": 30}


@pytest.mark.parametrize(
    ("fatos", "score", "prioridade"),
    [
        ({"ficha": ficha(cobrado="160")}, 0.30, "P2"),
        ({"ficha": ficha(cobrado="1700")}, 0.45, "P2"),
        ({"ficha": ficha("estorno_parcial", "850")}, 0.38, "P2"),
        ({"ficha": ficha("estorno_com_restocking", "850")}, 0.38, "P2"),
        ({"ficha": ficha("estorno_total", "850")}, 0.30, "P2"),
        ({"ficha": ficha("disputa", "850")}, 0.45, "P2"),
        ({"ficha": ficha("disputa", "850", estornado="850")}, 0.30, "P2"),
        ({"irritacao": 5}, 0.15, "P3"),
        (SEM_SINAL, 0.0, "P3"),
        ({"ameaca_disputa": True, "irritacao": 2}, 0.29, "P3"),
        ({"ameaca_disputa": True, "irritacao_subindo": True}, 0.30, "P2"),
        ({"ameaca_disputa": True, "irritacao": 5, "minutos_sem_resposta": 28.5}, 0.49, "P2"),
        ({"ameaca_disputa": True, "irritacao": 5, "minutos_sem_resposta": 30}, 0.50, "P1"),
        ({"ameaca_disputa": True, "ficha": ficha(cobrado="308")}, 0.69, "P1"),
        ({"ameaca_disputa": True, "ficha": ficha(cobrado="320")}, 0.70, "P0"),
        (TODOS | {"irritacao": 5, "ficha": ficha(cobrado="900")}, 1.0, "P0"),
    ],
)
def test_risco_soma_os_seis_fatores_e_corta_as_faixas(fatos, score, prioridade):
    saida = risco(**fatos)

    assert (saida.score, saida.prioridade) == (score, prioridade)


def test_celula_lida_pelo_jev_vence_o_motivo_e_perde_para_a_48h():
    assert risco("arrependimento", celula_lida="sac").celula == "sac"
    assert risco("entrega_pedido", celula_lida="bko").celula == "bko"
    assert definir_celula("entrega_pedido", None, True, risco("ruido").celula) == "48h"


@pytest.mark.parametrize(
    ("motivo", "submotivo", "da_48h", "celula"),
    [
        ("acompanhamento_reembolso", "informa_devolucao", True, "48h"),
        ("acompanhamento_reembolso", "informa_devolucao", False, "bko"),
        ("acompanhamento_reembolso", "instrucoes_devolucao", False, "retencao"),
        ("arrependimento", None, False, "retencao"),
        ("entrega_pedido", None, False, "sac"),
    ],
)
def test_celula_segue_a_ordem_48h_backoffice_retencao_e_sac(motivo, submotivo, da_48h, celula):
    assert definir_celula(motivo, submotivo, da_48h) == celula


@pytest.mark.parametrize(
    ("recusas", "irritado", "percentual", "valor", "humano"),
    [
        (0, False, "0.05", "17.40", False),
        (2, False, "0.15", "52.20", False),
        (0, True, "0.15", "52.20", False),
        (5, False, "0.30", "104.40", False),
        (6, False, "0.30", "104.40", True),
    ],
)
def test_oferta_sobre_valor_sem_taxas_com_teto(recusas, irritado, percentual, valor, humano):
    oferta = definir_oferta(
        EntradaOferta(
            motivo="cancelamento", ficha=ficha(), recusas_anteriores=recusas, irritado=irritado
        )
    )

    assert (oferta.percentual, oferta.valor_usd) == (Decimal(percentual), Decimal(valor))
    assert oferta.base_usd == Decimal("348.00")
    assert oferta.precisa_humano is humano


@pytest.mark.parametrize("recusas", range(12))
@pytest.mark.parametrize(("irritado", "inicio"), [(False, "0.05"), (True, "0.15")])
def test_tabela_de_ofertas_sobe_cinco_por_cento_por_recusa_ate_o_teto(recusas, irritado, inicio):
    entrada = EntradaOferta(
        motivo="arrependimento", ficha=ficha(), recusas_anteriores=recusas, irritado=irritado
    )
    desejado = Decimal(inicio) + recusas * Decimal("0.05")

    oferta = definir_oferta(entrada)

    assert oferta.percentual == min(desejado, Decimal("0.30"))
    assert oferta.precisa_humano is (desejado > Decimal("0.30"))


def test_oferta_de_saude_vai_para_humano():
    assert definir_oferta(EntradaOferta(motivo="saude", ficha=ficha())).precisa_humano


def test_oferta_sobre_base_incompleta_vai_para_humano():
    incompleta = ficha().model_copy(update={"base_incompleta": True})

    oferta = definir_oferta(EntradaOferta(motivo="arrependimento", ficha=incompleta))

    assert (oferta.precisa_humano, oferta.valor_usd) == (True, Decimal("17.40"))


def test_checagem_barra_jargao_sms_longo_e_valor_inventado():
    oferta = definir_oferta(EntradaOferta(motivo="cancelamento", ficha=ficha()))
    certo = "Podemos devolver 5% do produto de US$ 348,00, ou seja, US$ 17,40."
    assert checar_resposta(
        EntradaChecagem(texto=certo, canal="email", oferta=oferta, ficha=ficha())
    ).aprovada

    errado = checar_resposta(
        EntradaChecagem(texto="Seu upsell rende US$ 25,00 de volta.", canal="email", oferta=oferta)
    )
    assert errado.problemas == [
        "jargão interno no texto ao cliente: upsell",
        "valor US$ 25.00 não vem da oferta nem da ficha",
    ]
    longo = checar_resposta(EntradaChecagem(texto="a" * 1501, canal="sms"))
    assert longo.problemas == ["SMS com 1501 caracteres; o limite é 1500"]


@pytest.mark.parametrize(
    ("texto", "valores"),
    [
        ("US$ 17,40 e US$ 17.40", ["17.40"]),
        ("US$17.4 and $99.", ["17.40", "99"]),
        ("$1,234.56", ["1234.56"]),
        ("US$ 1.234,56", ["1234.56"]),
        ("$4,590 e US$ 4.590", ["4590"]),
        ("US$ 1,234,567.89", ["1234567.89"]),
        ("USD 25 or 30 dollars, 31 US dollars, 35,50 dólares", ["25", "30", "31", "35.50"]),
        (
            "USD$ 500, USD $ 501, 502.00 US$, 503$ and 504 bucks",
            ["500", "501", "502", "503", "504"],
        ),
        ("2 US$ 348.00 and 6 $17.40", ["348", "17.40"]),
        ("R$ 25,00, r$25, 5% e 30 days", []),
        ("R$ 30 ou US$ 17.40", ["17.40"]),
        ("paid$500, U$ 501, US$ -502 and $.99", ["500", "501", "502", "0.99"]),
        ("500 dollars 3 days later, a 501-dollar fee", ["500", "501"]),
        ("502 American dollars, 503 US-dollars, 504 dólares", ["502", "503", "504"]),
        ("US$ **17.40**, _25 dollars_, ＄30, US$ 31", ["17.40", "25", "30", "31"]),
        ("", []),
        ("Refund: 500.00 USD\n17.40 is 5%.", ["500"]),
        ("Refund: 500 USD - 348.00 was charged", ["500"]),
        ("We refund 500 USD—348.00 was charged", ["500", "348"]),
        ("348.00 USD 500.00 USD, 502USD $503", ["348", "500", "502", "503"]),
        ("- Refund: 17.40 USD\n- 2 bottles", ["17.40"]),
        ("* Refund: 17.40 USD\r\n* 2 bottles", ["17.40"]),
        ("1. Refund: 17.40 $\n2. Nothing else", ["17.40"]),
        ("17.40 USD - 5% of the price", ["17.40"]),
        ("1 - US$ 348.00\n2 - 30ml $17.40\nQty: 2\n$99", ["348", "17.40", "99"]),
        ("A. $348.00\nB. $17.40 and $99 grand total", ["348", "17.40", "99"]),
        ("We refund 500\ndollars or US$\n501", ["500", "501"]),
        ("500\u2011dollar, $\u2212501, $\u2013502, $+503", ["500", "501", "502", "503"]),
        ("$\u200b500, 5\u00ad01 dollars, $\ufe0f502, `503` USD", ["500", "501", "502", "503"]),
        (".99 dollars, paid,500 dollars, well...501 dollars", ["0.99", "500", "501"]),
        ("$999,999,999,999 e $100000000000", ["999999999999", "100000000000"]),
        ("17.40USD, 18.40US dollars, $19.40US", ["17.40", "18.40", "19.40"]),
    ],
)
def test_le_dolar_em_ingles_e_em_portugues(texto, valores):
    assert valores_em_dolar(texto) == {Decimal(v) for v in valores}


@pytest.mark.parametrize(
    "texto",
    [
        "US$ 3,48.00",
        "US$ 1.234.56",
        "US$ 0.175",
        "$348k",
        "US$ 348 mil",
        "348 thousand dollars",
        "US$ 348 000",
        "$348'000",
        "$" + "9" * 5000,
        "348 000.00 dollars",
        "348'000 USD",
        "9 348,00 dólares",
        "5'000.00 USD",
        "1 348.00 US$",
        "Devolvemos 348\n000 dólares",
        "Devolvemos 348 milhões de dólares",
        "348 mil dólares",
        "500-thousand dollars",
        "348-thousand-dollar",
        "348 thousands dollars",
        "348 millions of dollars",
        "348 hundred thousand bucks",
        "348bn USD",
        "348e3 dollars",
        "348..000 dollars",
        "$348-thousand",
        "$348 thousands",
        "$348 trillion",
        "US$ 348 trilhões",
        "$348bn",
        "$348  thousand",
        "348  thousand dollars",
        "$348 mm",
        "$348 grand",
        "$348..000",
        "$348 ,000",
        "$348e3",
        "$1,234,567,890,123",
        "1.234.567.890.123 dollars",
    ],
)
def test_valor_que_nao_da_para_ler_e_barrado(texto):
    saida = checar_resposta(EntradaChecagem(texto=texto, canal="email", ficha=ficha()))
    assert saida.problemas == ["texto cita valor em dólar que não dá para ler com certeza"]


@pytest.mark.parametrize(
    "trecho",
    ["9", "100 ", "1.", "1..", "1a", "$", "$ ", "1 $", "1 - ", "\n", "k", "1 thousand ", "1k "],
)
def test_texto_repetido_nao_trava_a_leitura(trecho):
    inicio = process_time()
    valores_em_dolar(trecho * 20_000)
    assert process_time() - inicio < 2


def test_checagem_aceita_em_ingles_o_que_a_oferta_diz_e_barra_o_resto():
    oferta = definir_oferta(EntradaOferta(motivo="cancelamento", ficha=ficha()))
    certo = "We can refund 5% of the US$ 348.00 product price, which is $17.40."
    assert checar_resposta(
        EntradaChecagem(texto=certo, canal="email", oferta=oferta, ficha=ficha())
    ).aprovada

    errado = EntradaChecagem(texto="We can refund $99.00.", canal="email", oferta=oferta)
    assert checar_resposta(errado).problemas == ["valor US$ 99.00 não vem da oferta nem da ficha"]


def test_sem_oferta_so_passa_valor_da_ficha():
    devolvido = ficha("estorno_parcial").model_copy(update={"estornado_usd": Decimal("40.00")})

    def problemas(texto, dados=devolvido):
        return checar_resposta(EntradaChecagem(texto=texto, canal="email", ficha=dados)).problemas

    assert problemas("You paid $364.66 and received US$ 40.00.") == []
    assert problemas("You get $500.") == ["valor US$ 500.00 não vem da oferta nem da ficha"]
    assert problemas("US$ 348,00 ou US$ 348.00") == []
    assert problemas("You get $500.", None) == ["texto cita valor em dólar sem ficha do pedido"]


def test_valor_informado_por_quem_chama_tambem_passa():
    entradas = [EntradaChecagem(texto=t, canal="email") for t in ("You paid $25.00.", "It is $26.")]
    achados = [checar_resposta(entrada, {Decimal("25")}).problemas for entrada in entradas]

    assert achados == [[], ["valor US$ 26.00 não vem da oferta nem da ficha"]]


def test_gravacao_nunca_sobrescreve_o_humano():
    entrada = EntradaGravacao(
        conversa_id=10,
        atributos={"ia_motivo": "rastreio", "ia_pedido": "A2KZ8KVJ"},
        nota_privada="Sugestão da Athena",
        etiquetas=["ia-sugeriu"],
        celula="sac",
    )

    saida = planejar_gravacao_chatwoot(entrada, editados_pelo_humano={"ia_pedido", "celula"})

    assert saida.gravados == ["ia_motivo", "nota_privada", "etiqueta:ia-sugeriu"]
    assert saida.preservados_do_humano == ["ia_pedido"]
