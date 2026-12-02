import json
import logging
import traceback

import httpx
import pytest
from briefing_falso import briefing as caso_base

from athena.ferramentas.contratos import Oferta
from athena.ia.estruturado import ErroSemResposta, Uso
from athena.ia.openrouter import ErroFormato, ErroModelo, ErroSemSaldo, ErroTempo, ErroZDR
from athena.ia.texto import TextoDoModelo
from athena.redator.briefing import PedidoDoBriefing
from athena.redator.configuracao import ConfiguracaoRedator
from athena.redator.pedidos import NAO_PROCURADO
from athena.redator.redator import (
    ESPANHOL_PARCIAL,
    ESPERA_POR_TENTATIVA,
    Redacao,
    escrever_com,
    redigir,
)

SEGREDO = "frase-inventada-do-cliente"
CHAVE = "chave-inventada"
PADROES = "PADROES-DO-CASO"
INGLES = "Hello, Mr. Sample! I found your order and I will take care of it for you.\n\nHelena Prado"
PORTUGUES = (
    "Olá, Sr. Sample! Encontrei o seu pedido e vou cuidar de tudo para você.\n\nHelena Prado"
)
ESPANHOL = (
    "Hola, Sr. Sample! Es posible que usted tenga dudas: encontré su pedido y voy a cuidar de"
    " todo para usted.\n\nHelena Prado"
)
INVENTADO = INGLES + "\nMost customers of this product open 47 bottles of it."


def resposta(*blocos, parada="stop", custo=0.01):
    texto = "\n\n".join(f"```resposta\n{bloco}\n```" for bloco in blocos)
    return TextoDoModelo(texto, parada, Uso("modelo-usado", custo, 100, 20))


def solta(texto):
    return TextoDoModelo(texto, "stop", Uso("modelo-usado", None, 100, 20))


CERTA = resposta(INGLES, PORTUGUES)
RUIM = resposta(INVENTADO, PORTUGUES)


class Escritor:
    def __init__(self, *respostas):
        self.fila = list(respostas)
        self.chamadas = []

    def __call__(self, mensagens):
        self.chamadas.append([dict(m) for m in mensagens])
        proxima = self.fila.pop(0)
        if isinstance(proxima, Exception):
            raise proxima
        return proxima


def briefing(**mudancas):
    base = {
        "cliente": "Daniel Sample",
        "objetivo": "dizer que o pedido foi encontrado",
        "mensagens_do_cliente": f"Where is my order? {SEGREDO}",
        "primeiro_contato": False,
    }
    return caso_base(**base | mudancas)


def escrita(*respostas, **mudancas):
    escritor = Escritor(*respostas)
    return redigir(briefing(**mudancas), escritor, PADROES), escritor.chamadas


def test_texto_certo_sai_na_primeira_com_o_do_cliente_primeiro():
    saida, [[sistema, pedido]] = escrita(CERTA, personalizacao="Prefiro tom direto.")

    assert saida.aprovada
    assert (saida.texto_cliente, saida.texto_revisao) == (INGLES, PORTUGUES)
    assert (saida.falta, saida.aviso, saida.problemas, saida.usos) == (None, None, (), (CERTA.uso,))
    assert (sistema["role"], pedido["role"]) == ("system", "user")
    assert PADROES in sistema["content"] and "Prefiro tom direto." in sistema["content"]
    assert "EN-US primeiro" in pedido["content"] and SEGREDO in pedido["content"]


def test_cliente_em_portugues_recebe_o_bloco_em_portugues():
    saida, _ = escrita(resposta(PORTUGUES, INGLES), idioma="pt")

    assert (saida.texto_cliente, saida.texto_revisao) == (PORTUGUES, INGLES)


def test_padroes_recebidos_valem_como_fonte_na_conferencia():
    prazo = resposta(INGLES + "\nThe guarantee is 60 days.", PORTUGUES)

    assert redigir(briefing(), Escritor(prazo), "A garantia é de 60 dias.").aprovada
    assert not redigir(briefing(), Escritor(prazo, prazo), PADROES).aprovada


def test_problema_volta_uma_vez_com_o_texto_anterior_e_o_motivo():
    saida, [primeira, segunda] = escrita(RUIM, CERTA)

    assert saida.texto_cliente == INGLES
    assert segunda[:2] == primeira
    anterior, correcao = segunda[2:]
    assert anterior == {"role": "assistant", "content": RUIM.conteudo}
    assert correcao["role"] == "user"
    assert "CORREÇÃO OBRIGATÓRIA" in correcao["content"] and "47" in correcao["content"]
    assert saida.usos == (RUIM.uso, CERTA.uso)


def test_problema_que_persiste_nao_vira_texto_ao_cliente():
    saida, chamadas = escrita(RUIM, RUIM, CERTA)

    assert len(chamadas) == len(saida.usos) == 2
    assert not saida.aprovada
    assert (saida.texto_cliente, saida.texto_revisao) == (None, None)
    assert saida.rascunho == (INVENTADO, PORTUGUES)
    assert [p.codigo for p in saida.problemas] == ["numero"]


@pytest.mark.parametrize("texto", [INGLES, "", f"```resposta\n{INGLES}\n```"])
def test_texto_sem_os_dois_blocos_nunca_vira_resposta(texto):
    saida, [_, segunda] = escrita(solta(texto), solta(texto))

    assert (saida.aprovada, saida.rascunho, saida.texto_cliente) == (False, None, None)
    assert [p.codigo for p in saida.problemas] == ["formato"]
    assert segunda[2]["content"] == (texto or "(sem texto)")


@pytest.mark.parametrize("parada", ["length", "content_filter", None])
def test_texto_cortado_e_recusado_mesmo_com_os_dois_blocos(parada):
    cortada = resposta(INGLES, PORTUGUES, parada=parada)

    saida, [_, segunda] = escrita(cortada, cortada)

    assert saida.texto_cliente is None
    assert [p.codigo for p in saida.problemas] == ["cortado"]
    assert "Escreva mais curto" in segunda[3]["content"]


@pytest.mark.parametrize(
    "modelo_disse",
    [
        solta("FALTA: o que o cliente pediu"),
        solta("**FALTA:** o que o cliente pediu\r\nMais nada."),
        solta("__FALTA:__ o que o cliente pediu"),
        solta("`FALTA: o que o cliente pediu`"),
        resposta("**FALTA**: o que o cliente pediu", "**FALTA**: what they asked for"),
        resposta(INGLES, f"{PORTUGUES}\n_FALTA_ : o que o cliente pediu_"),
        resposta("FALTA: o que o cliente pediu", "FALTA: what the customer asked for"),
        resposta(INGLES, f"{PORTUGUES}\n- FALTA: o que o cliente pediu"),
    ],
)
def test_falta_de_dado_para_na_hora_e_nunca_vira_texto(modelo_disse):
    saida, chamadas = escrita(modelo_disse)

    assert (saida.falta, saida.rascunho) == ("o que o cliente pediu", None)
    assert (saida.aprovada, saida.texto_cliente) == (False, None)
    assert (len(chamadas), saida.usos) == (1, (modelo_disse.uso,))


def test_falta_na_correcao_para_com_os_dois_custos():
    saida, _ = escrita(RUIM, solta("FALTA: o pedido"))

    assert (saida.falta, saida.rascunho, len(saida.usos)) == ("o pedido", None, 2)


def test_falta_fora_dos_blocos_ou_vazia_nao_engana():
    com_blocos = TextoDoModelo("FALTA: nada\n" + CERTA.conteudo, "stop", CERTA.uso)
    assert escrita(com_blocos)[0].texto_cliente == INGLES

    for texto in ["FALTA:\n\nHello", "FALTA: ** __", "FALTA: o pedido\n```resposta\n```"]:
        vazia, chamadas = escrita(solta(texto), solta(texto))
        assert (vazia.falta, [p.codigo for p in vazia.problemas]) == (None, ["formato"])
        assert len(chamadas) == 2


def test_pedido_de_outra_pessoa_e_oferta_sem_pedido_escrevem_sem_o_pedido_e_pedem_o_dado():
    de_outro = [PedidoDoBriefing(codigo="A1BZ2C3D", dono="Maria Outra")]
    sem_indicacao = [PedidoDoBriefing(codigo="A1BZ2C3D"), PedidoDoBriefing(codigo="A4EZ5F6G")]
    oferta = Oferta(percentual="0.05", valor_usd="17.40", base_usd="348")
    for motivo, mudancas in {
        "outra pessoa": {"pedidos": de_outro},
        "de qual pedido": {"pedidos": sem_indicacao, "oferta": oferta},
    }.items():
        saida, [[_, pedido]] = escrita(CERTA, **mudancas)
        dados = json.loads(pedido["content"].split("```json\n")[1].split("\n```")[0])
        assert motivo in saida.aviso and saida.texto_cliente == INGLES
        assert not {"pedidos", "oferta"} & dados.keys() and "confirmá-lo" in dados["objetivo"]
        assert (dados["pedido_localizado"], dados["nao_dizer"]) == (False, NAO_PROCURADO)


def test_cliente_em_espanhol_recebe_espanhol_e_portugues_sem_trocar_palavras_do_espanhol():
    saida, [[_, pedido]] = escrita(resposta(ESPANHOL, PORTUGUES), idioma="es")
    errada, _ = escrita(CERTA, CERTA, idioma="es")
    de_outro = [PedidoDoBriefing(codigo="A1BZ2C3D", dono="Maria Outra")]
    pendente, _ = escrita(resposta(ESPANHOL, PORTUGUES), idioma="es", pedidos=de_outro)

    assert (saida.texto_cliente, saida.texto_revisao) == (ESPANHOL, PORTUGUES)
    assert saida.aviso == errada.aviso == ESPANHOL_PARCIAL
    assert "outra pessoa" in pendente.aviso and pendente.aviso.endswith(ESPANHOL_PARCIAL)
    assert "espanhol primeiro, depois PT-BR" in pedido["content"]
    assert "inteiro em espanhol" in errada.problemas[0].detalhe


def test_pedido_de_outra_pessoa_tira_o_produto_e_a_ficha_dele_e_mantem_o_da_caixa():
    de_outro = [PedidoDoBriefing(codigo="A1BZ2C3D", dono="Maria Outra", produto="Vita Exemplo")]
    ficha = {"pedidos": de_outro, "ficha_do_produto": "Ficha oficial da Vita."}
    _, [[_, do_pedido]] = escrita(CERTA, produto="Vita Exemplo", **ficha)
    _, [[_, da_caixa]] = escrita(CERTA, produto="Produto da Caixa", **ficha)

    assert "Vita" not in do_pedido["content"] and "produto_sem_ficha" not in do_pedido["content"]
    assert "Produto da Caixa" in da_caixa["content"]


def test_grafia_e_nome_de_quem_assina_sao_corrigidos_nos_dois_blocos():
    errada = INGLES.replace("order", "adress").replace("Helena Prado", "Helna Prado")

    saida, _ = escrita(resposta(errada, PORTUGUES.replace("Helena Prado", "Helena Prdo")))

    assert "your address" in saida.texto_cliente
    assert saida.texto_cliente.endswith("\nHelena Prado")
    assert saida.texto_revisao == PORTUGUES


@pytest.mark.parametrize(
    ("erro", "custo"), [(ErroTempo("x"), None), (ErroSemResposta("x", 0.02), 0.02)]
)
def test_falha_do_modelo_na_correcao_preserva_o_rascunho_recusado(erro, custo):
    saida, _ = escrita(RUIM, erro)

    assert saida.rascunho == (INVENTADO, PORTUGUES)
    assert (saida.texto_cliente, [p.codigo for p in saida.problemas]) == (None, ["numero"])
    assert saida.usos == (RUIM.uso, Uso(None, custo, None, None))


@pytest.mark.parametrize("erro", [ErroModelo("x"), ErroFormato("x"), ErroZDR("x")])
def test_falha_na_primeira_chamada_sobe_sem_nova_tentativa(erro):
    escritor = Escritor(erro, CERTA)

    with pytest.raises(type(erro)):
        redigir(briefing(), escritor, PADROES)
    assert len(escritor.chamadas) == 1


@pytest.mark.parametrize("erro", [ErroZDR("x"), ErroSemSaldo("x")])
def test_erro_bloqueante_sobe_tambem_na_correcao(erro):
    with pytest.raises(type(erro)):
        escrita(RUIM, erro)


def test_redacao_so_e_aprovada_com_rascunho_e_sem_problema():
    assert not Redacao().aprovada
    assert not Redacao(falta="x").aprovada
    assert Redacao(rascunho=("a", "b")).aprovada


def com_servidor(responder):
    configuracao = ConfiguracaoRedator(
        modelo="autor/modelo", esforco="minimal", temperatura=0.4, max_tokens=3000, ligado=True
    )
    cliente = httpx.Client(transport=httpx.MockTransport(responder))
    return cliente, escrever_com(configuracao, chave=CHAVE, cliente=cliente)


def test_usa_o_modelo_configurado_com_zdr_e_prazo_curto():
    pedidos = []

    def responder(pedido):
        pedidos.append(pedido)
        escolha = {"message": {"content": CERTA.conteudo}, "finish_reason": "stop"}
        return httpx.Response(200, json={"choices": [escolha]})

    cliente, escrever = com_servidor(responder)
    with cliente:
        assert redigir(briefing(), escrever, PADROES).aprovada

    [pedido] = pedidos
    corpo = json.loads(pedido.content)
    assert (corpo["model"], corpo["max_tokens"]) == ("autor/modelo", 3000)
    assert (corpo["temperature"], corpo["reasoning"]) == (0.4, {"effort": "minimal"})
    assert corpo["provider"]["zdr"] is True
    assert pedido.headers["authorization"] == f"Bearer {CHAVE}"
    assert pedido.extensions["timeout"]["read"] == ESPERA_POR_TENTATIVA == 45


def test_nada_do_caso_aparece_em_repr_log_ou_erro(caplog):
    pedidos = []

    def recusar(pedido):
        pedidos.append(pedido)
        return httpx.Response(500, text=SEGREDO)

    cliente, escrever = com_servidor(recusar)
    with cliente, caplog.at_level(logging.DEBUG), pytest.raises(ErroModelo) as falha:
        redigir(briefing(), escrever, PADROES)
    assert len(pedidos) == 1
    saidas = [
        repr(escrever),
        repr(escrita(RUIM, RUIM)[0]),
        repr(escrita(solta(f"FALTA: {SEGREDO}"))[0]),
        caplog.text,
        "".join(traceback.format_exception(falha.value)),
    ]

    for saida in saidas:
        for proibido in (SEGREDO, "Sample", "47 bottles", CHAVE):
            assert proibido not in saida
