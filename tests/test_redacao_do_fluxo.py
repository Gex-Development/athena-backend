import json
import logging
import time
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest

from athena.agentes import redacao, regras
from athena.agentes.modelos import PedidoDeTexto, SaidaPedido
from athena.agentes.redacao import (
    ANTIGAS_CORTADAS,
    ASSINATURA,
    COMECO_DA_MENSAGEM,
    FIM_DA_MENSAGEM,
    MAX_DO_CLIENTE,
    NAO_PROCURADO,
    SEM_RESPOSTA,
    TRECHO_CORTADO,
    Redator,
    idioma_de,
    montar_briefing,
    nome_escrito,
)
from athena.conhecimento.padroes import ARQUIVO
from athena.eventos.medicao import Medicao, Passo
from athena.ferramentas.contratos import Canal, Oferta, Rastreio, TrechoConhecimento
from athena.ferramentas.registro import ErroEntrada
from athena.fila import MAX_TENTATIVAS
from athena.ia.openrouter import ErroModelo, ErroTempo
from athena.redator.fatos import MAX_FICHA
from athena.redator.oferta import valores_do_caso
from athena.redator.rascunho import conferir_fatos
from athena.redator.redator import ESPANHOL_PARCIAL
from tests.fluxo_falso import entrada, fala, mensagem
from tests.jev_falso import CATALOGO
from tests.test_modelos_fluxo import FICHA, PEDIDO
from tests.test_redator import CERTA, ESPANHOL, INGLES, INVENTADO, PORTUGUES, RUIM, resposta
from tests.test_redator_configuracao import CERTA as CONFIGURACAO
from tests.test_redator_configuracao import engine_com
from tests.test_regras_fluxo import avaliacao, classe

TEXTO = "Where is my order? I want to cancel it."
COMPRADO = PEDIDO.model_copy(
    update={"produto": "Vita", "comprado_em": datetime(2026, 11, 2, 2, 0, tzinfo=UTC)}
)
ACHADO = SaidaPedido(
    situacao="encontrado",
    pedidos=[COMPRADO],
    ficha=FICHA,
    rastreios=[Rastreio(codigo_rastreio="RASTREIO-1")],
)
OFERTA = Oferta(percentual="0.05", valor_usd="4.50", base_usd="90")


def conversa(texto=TEXTO, **campos):
    base = {"mensagem": mensagem(texto), "falas": [fala(texto)], "nome": "Daniel Sample"}
    return entrada(**base | campos)


def caso(**campos):
    base = {
        "entrada": conversa(),
        "classificacao": classe("entrega_pedido"),
        "pedido": ACHADO,
        "avaliacao": avaliacao(),
    }
    return PedidoDeTexto(**base | campos)


def briefing(**campos):
    return montar_briefing(caso(**campos), CATALOGO)


class Modelo:
    def __init__(self, *respostas):
        self.respostas, self.corpos = list(respostas), []

    def responder(self, pedido):
        self.corpos.append(json.loads(pedido.content))
        proxima = self.respostas.pop(0)
        if isinstance(proxima, int):
            return httpx.Response(proxima, json={})
        escolha = {"message": {"content": proxima.conteudo}, "finish_reason": "stop"}
        uso = {"cost": 0.01}
        corpo = {"choices": [escolha], "model": "autor/usado", "usage": uso}
        return httpx.Response(200, json=corpo)


def redigir(*respostas, configuracao=CONFIGURACAO, ficha=None, **campos):
    modelo = Modelo(*respostas)
    http = httpx.Client(transport=httpx.MockTransport(modelo.responder))
    medicao = Medicao(passo=Passo.REDACAO, versao_catalogo="v3.4", conversa_id=77)
    redator = Redator(engine_com(configuracao), CATALOGO, "chave", http, ficha)
    return redator(caso(**campos), medicao), modelo, medicao


@pytest.mark.parametrize(
    ("texto", "idioma"),
    [
        (TEXTO, "en"),
        ("Quero cancelar meu pedido, não recebi nada", "pt"),
        ("Quiero cancelar mi pedido, por favor", "es"),
        ("¿Dónde está mi pedido?", "es"),
        ("ok", "en"),
        ("Onde está meu pedido?", "pt"),
        ("Quero cancelar o pedido", "pt"),
        ("Quero o meu dinheiro de volta", "pt"),
        ("Cancel my order. Maria De La Cruz, Los Angeles", "en"),
        ("Stop charging me. Maria de la Peña, P.O. Box 9, Las Vegas", "en"),
        ("No quiero más", "es"),
        ("Cancelar pedido", None),
    ],
)
def test_idioma_do_cliente(texto, idioma):
    assert idioma_de(texto) == idioma


def test_briefing_leva_o_caso_com_o_pedido_certo():
    pronto = briefing(entrada=conversa(canal="sms"), oferta=OFERTA)

    assert (pronto.cliente, pronto.assinatura) == ("Daniel Sample", ASSINATURA)
    assert pronto.objetivo.endswith("sobre: Entrega & Pedido recebido.")
    assert (pronto.mensagens_do_cliente, pronto.canal) == (TEXTO, Canal.SMS)
    assert (pronto.idioma, pronto.primeiro_contato, pronto.pedido_localizado) == ("en", True, True)
    [pedido] = pronto.pedidos
    assert (pedido.codigo, pedido.produto, pedido.rastreio) == ("AB12CD34", "Vita", "RASTREIO-1")
    assert (pedido.valor_sem_taxas_usd, pedido.valor_cobrado_usd) == (Decimal(90), Decimal(100))
    assert pedido.comprado_em == date(2026, 11, 1)
    assert (pronto.produto, pronto.oferta, pronto.nao_dizer) == ("Vita", OFERTA, None)


def test_pedido_incerto_nao_chega_ao_texto():
    duvida = COMPRADO.model_copy(update={"codigo_incerto": True})
    pronto = briefing(pedido=SaidaPedido(situacao="encontrado", pedidos=[duvida]), oferta=OFERTA)

    assert (pronto.pedidos, pronto.pedido_localizado) == ((), False)
    assert (pronto.oferta, pronto.produto, pronto.nao_dizer) == (None, None, NAO_PROCURADO)


@pytest.mark.parametrize(
    ("situacao", "proibido"),
    [("indisponivel", NAO_PROCURADO), ("ambiguo", NAO_PROCURADO), ("sem_chave", None)],
)
def test_sem_busca_certa_o_texto_nao_pode_dizer_se_achou_o_pedido(situacao, proibido):
    pronto = briefing(pedido=SaidaPedido(situacao=situacao))

    assert (pronto.nao_dizer, pronto.pedidos) == (proibido, ())


def test_com_dois_pedidos_o_rastreio_e_a_ficha_de_um_nao_vao_para_o_outro():
    outro = COMPRADO.model_copy(update={"codigo": "CD34EF56", "codigos_do_grupo": []})
    pronto = briefing(pedido=ACHADO.model_copy(update={"pedidos": [COMPRADO, outro]}))

    assert [p.rastreio for p in pronto.pedidos] == [None, None]
    assert [p.valor_cobrado_usd for p in pronto.pedidos] == [Decimal(100), None]


def test_conversa_longa_tira_a_mensagem_mais_antiga_e_avisa():
    antigas = [
        fala(f"{palavra} " * 1_500, 9 - n) for n, palavra in enumerate(("um", "dois", "tres"))
    ]

    escrito = briefing(entrada=conversa(falas=[*antigas, fala(TEXTO)])).mensagens_do_cliente

    assert len(escrito) <= MAX_DO_CLIENTE and escrito.endswith(TEXTO)
    assert escrito.startswith(f"{ANTIGAS_CORTADAS}\n\ndois ") and " um " not in escrito


def test_mensagem_longa_guarda_o_pedido_do_fim_e_corta_o_meio_entre_palavras():
    pedido = "So please cancel my subscription and refund the last charge."
    longa = " ".join(f"w{n}" for n in range(1_500)) + f" {pedido}"

    escrito = briefing(entrada=conversa(texto=longa)).mensagens_do_cliente

    assert escrito.startswith("w0 w1 ") and escrito.endswith(pedido)
    assert f" {TRECHO_CORTADO} " in escrito
    assert set(escrito.replace(TRECHO_CORTADO, " ").split()) <= set(longa.split())


def citando(codigo):
    duplo = COMPRADO.model_copy(update={"codigos_do_grupo": ["BB22CC33"]})
    pedido = ACHADO.model_copy(update={"pedidos": [duplo]})
    fala_com_codigo = conversa(f"Please cancel my order {codigo}")
    return {"entrada": fala_com_codigo, "pedido": pedido, "oferta": OFERTA}


@pytest.mark.parametrize("codigo", ["AB12CD34", "BB22CC33"])
def test_codigo_que_o_cliente_escreveu_vira_o_pedido_a_cancelar(codigo):
    pronto = briefing(**citando(f"#{codigo.lower()}-B001"))

    assert (pronto.pedido_a_cancelar, pronto.oferta) == (codigo, OFERTA)


def test_codigo_que_nao_e_do_pedido_achado_tira_o_pedido_e_a_oferta_do_texto():
    pronto = briefing(**citando("CD34EF56"))

    assert (pronto.pedidos, pronto.pedido_a_cancelar, pronto.oferta) == ((), None, None)
    assert pronto.nao_dizer == NAO_PROCURADO


def test_oferta_com_outro_codigo_do_grupo_citado_vira_texto_sem_o_pedido_e_sem_a_oferta():
    saida, modelo, _ = redigir(CERTA, **citando("BB22CC33"))

    pedido = modelo.corpos[0]["messages"][1]["content"]
    assert (saida.texto, saida.sem_texto) == (INGLES, None)
    assert "de qual pedido" in saida.falta and "confirmá-lo" in pedido
    assert "AB12CD34" not in pedido and "4.50" not in pedido


def test_oferta_que_precisa_de_uma_pessoa_e_base_incompleta_ficam_fora():
    pronto = briefing(oferta=OFERTA.model_copy(update={"precisa_humano": True}))
    ficha = FICHA.model_copy(update={"base_incompleta": True})
    incompleta = briefing(pedido=ACHADO.model_copy(update={"ficha": ficha}))

    assert pronto.oferta is None
    assert incompleta.pedidos[0].valor_sem_taxas_usd is None


def test_conversa_respondida_nao_e_primeiro_contato_e_sem_motivo_o_objetivo_e_neutro():
    falas = [fala("Hello", 9), fala("Hi, I am here", 5, autor="agente"), fala(TEXTO)]
    pronto = briefing(entrada=conversa(falas=falas), classificacao=classe(None))

    assert not pronto.primeiro_contato
    assert briefing(entrada=conversa(recusas_anteriores=None)).primeiro_contato
    assert not briefing(entrada=conversa(leitura_completa=False)).primeiro_contato
    assert pronto.mensagens_do_cliente == f"Hello\n\n{TEXTO}"
    assert pronto.respostas_da_equipe == "Hi, I am here"
    assert pronto.objetivo == "Responder à última mensagem do cliente."


def test_mensagem_longa_guarda_o_pedido_do_comeco_e_corta_o_encaminhado():
    pedido = "I need to return my order and get a refund."
    longa = f"{pedido}\n\n----- Forwarded Message -----\n" + "x " * 9_000
    pronto = briefing(entrada=conversa(texto=longa))
    assert pronto.mensagens_do_cliente.startswith(pedido)
    assert len(pronto.mensagens_do_cliente) <= COMECO_DA_MENSAGEM + FIM_DA_MENSAGEM + 30


@pytest.mark.parametrize(
    ("texto", "nome"),
    [
        ("Hi, my name is Dolores! I have questions about my order.", "Dolores"),
        ("Olá, meu nome é Ana Paula Souza e quero cancelar.", "Ana"),
        ("meu nome e Ana, quero cancelar", "Ana"),
        ("My Name Is Dolores And I Need Help With My Order", "Dolores"),
        ("My name is Jean-Luc, where is my order?", "Jean-Luc"),
        ("My name is O'Brien and I want a refund", "O'Brien"),
        ("My name is\nThe order never arrived", None),
        ("My name is Not Important", None),
        ("Hola, me llamo José. ¿Dónde está mi pedido?", "José"),
        ("my name is not important, where is my order?", None),
    ],
)
def test_contato_sem_nome_usa_o_nome_que_o_cliente_escreveu(texto, nome):
    pronto = briefing(entrada=conversa(texto=texto, nome="+1 559 363 6464"))
    assert getattr(pronto, "cliente", None) == nome


@pytest.mark.parametrize(
    "palavra",
    ["On", "In", "At", "Under", "Dr", "Please", "Hi", "Hello", "Thanks", "Spelled", "Em", "No"]
    + ["Na", "Por", "Obrigado", "Olá", "Hola", "Gracias"],
)
def test_palavra_que_nao_e_nome_depois_da_apresentacao_nao_vira_nome(palavra):
    assert nome_escrito(f"My Name Is {palavra} The Order") is None


@pytest.mark.parametrize(
    ("trocas", "falta"),
    [
        ({"nome": None}, "nome"),
        ({"nome": "ana@exemplo.com"}, "nome"),
        ({"nome": "+1 305 555 0199"}, "nome"),
        ({"texto": " "}, "sem texto"),
    ],
)
def test_sem_nome_ou_sem_texto_o_redator_nao_e_chamado(trocas, falta):
    saida, modelo, _ = redigir(entrada=conversa(**trocas))

    assert (saida.sem_texto, modelo.corpos) == ("falta_dado", [])
    assert falta in saida.falta


def test_texto_aprovado_leva_os_valores_ja_conferidos_e_a_medicao():
    trecho = TrechoConhecimento(titulo="t", texto="TRECHO-NOVO", fonte="x.md")

    saida, modelo, medicao = redigir(CERTA, trechos=[trecho])

    assert (saida.texto, saida.sem_texto) == (INGLES, None)
    padroes = ARQUIVO.read_text(encoding="utf-8")
    assert saida.valores_conhecidos == valores_do_caso(briefing(), padroes).conhecidos
    assert (medicao.chamadas_ia, medicao.custo_usd, medicao.modelo) == (1, 0.01, "autor/usado")
    [corpo] = modelo.corpos
    assert (corpo["model"], corpo["provider"]["zdr"]) == ("autor/modelo", True)
    assert "TRECHO-NOVO" in corpo["messages"][0]["content"]


def test_conferencia_do_fluxo_aceita_so_os_valores_que_o_redator_conferiu():
    rascunho, _, _ = redigir(CERTA)
    com_valor = rascunho.model_copy(update={"texto": "You paid US$ 100.00."})
    inventado = rascunho.model_copy(update={"texto": "You paid US$ 77.00."})

    assert regras.conferir(com_valor, Canal.EMAIL, None, None).aprovada
    assert not regras.conferir(inventado, Canal.EMAIL, None, None).aprovada


def test_texto_reprovado_duas_vezes_sai_com_os_problemas_e_o_rascunho():
    saida, _, medicao = redigir(RUIM, RUIM)

    assert (saida.texto, saida.sem_texto, medicao.chamadas_ia) == (INVENTADO, None, 2)
    assert "47" in saida.problemas[0]


def test_texto_reprovado_duas_vezes_sem_rascunho_sai_sem_texto():
    saida, _, medicao = redigir(resposta(INVENTADO), resposta(INVENTADO))

    assert (saida.texto, saida.sem_texto, medicao.chamadas_ia) == (None, "reprovado", 2)
    assert saida.problemas


@pytest.mark.parametrize("configuracao", [CONFIGURACAO | {"ligado": False}, {"modelo": 1}])
def test_redator_desligado_ou_mal_configurado_devolve_a_uma_pessoa(configuracao):
    saida, modelo, _ = redigir(configuracao=configuracao)

    assert (saida.sem_texto, modelo.corpos) == ("falta_dado", [])


def test_cliente_em_espanhol_recebe_o_texto_em_espanhol_com_a_revisao_em_portugues():
    certa = resposta(ESPANHOL, PORTUGUES)
    saida, modelo, _ = redigir(certa, entrada=conversa("Quiero cancelar mi pedido, por favor"))

    assert (saida.texto, saida.sem_texto, saida.falta) == (ESPANHOL, None, ESPANHOL_PARCIAL)
    assert "espanhol primeiro" in modelo.corpos[0]["messages"][1]["content"]


def test_texto_reprovado_leva_o_aviso_para_a_nota():
    saida, _, _ = redigir(RUIM, RUIM, entrada=conversa("Quiero cancelar mi pedido, por favor"))

    assert (saida.texto, saida.sem_texto, saida.falta) == (INVENTADO, None, ESPANHOL_PARCIAL)
    assert saida.problemas


def test_modelo_fora_volta_a_fila_e_na_ultima_tentativa_vira_nota_sem_texto(caplog):
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ErroModelo):
            redigir(500)
        saida, _, medicao = redigir(500, entrada=conversa(tentativa=MAX_TENTATIVAS))

    assert (saida.sem_texto, medicao.chamadas_ia, medicao.sem_custo) == ("falta_dado", 1, 1)
    assert TEXTO not in caplog.text and "Daniel" not in caplog.text


def test_queda_na_reescrita_segue_a_regra_do_erro_do_modelo():
    with pytest.raises(ErroModelo):
        redigir(RUIM, 500)
    saida, _, medicao = redigir(RUIM, 500, entrada=conversa(tentativa=MAX_TENTATIVAS))

    assert (saida.sem_texto, saida.falta) == ("falta_dado", SEM_RESPOSTA)
    assert (medicao.chamadas_ia, medicao.sem_custo) == (2, 1)


def test_redator_que_passa_do_prazo_volta_a_fila_e_na_ultima_tentativa_vira_nota_sem_texto():
    redator = Redator(engine_com(CONFIGURACAO), CATALOGO, "chave")
    medicao = Medicao(passo=Passo.REDACAO, versao_catalogo="v3.4", conversa_id=77)

    with pytest.raises(ErroTempo):
        redator.sem_tempo(caso(), medicao)
    saida = redator.sem_tempo(caso(entrada=conversa(tentativa=MAX_TENTATIVAS)), medicao)

    assert (saida.sem_texto, saida.falta) == ("falta_dado", SEM_RESPOSTA)


def test_a_ficha_oficial_do_produto_vai_ao_redator():
    pedidos = []

    def buscar(produto):
        pedidos.append(produto)
        return "[Ficha oficial: Vita]\nApoia a energia."

    _, modelo, _ = redigir(CERTA, ficha=buscar)

    assert pedidos == ["Vita"]
    assert "Apoia a energia." in json.dumps(modelo.corpos[0], ensure_ascii=False)


def demorar(_):
    time.sleep(0.4)
    return "tarde"


def cair(_):
    raise ErroEntrada("segredo")


@pytest.mark.parametrize("buscar", [lambda _: "", cair, demorar])
def test_sem_ficha_o_redator_escreve_sem_descrever_o_produto(buscar, monkeypatch, caplog):
    monkeypatch.setattr(redacao, "PRAZO_DA_FICHA", 0.05)

    saida, modelo, _ = redigir(CERTA, ficha=buscar)

    assert saida.texto
    corpo = json.dumps(modelo.corpos[0], ensure_ascii=False)
    assert "não tem ficha oficial" in corpo and "tarde" not in corpo
    assert "segredo" not in caplog.text


def test_a_conferencia_so_aceita_o_trecho_da_ficha_que_o_modelo_recebeu():
    longa = "Apoia a energia. " * 900 + "Use por 180 days."
    redator = Redator(engine_com(CONFIGURACAO), CATALOGO, "chave", ficha=lambda _: longa)

    com_ficha = redator.com_ficha(briefing())

    assert len(com_ficha.ficha_do_produto) <= MAX_FICHA
    problemas = conferir_fatos("You have 180 days.", com_ficha, "")
    assert "prazo" in [problema.codigo for problema in problemas]
