import asyncio
from functools import partial
from types import SimpleNamespace

import pytest
from agno.workflow import Workflow

from athena.agentes.etapas import Etapas, para_o_sensor
from athena.agentes.modelos import GravacaoRecusada, PedidoDeTexto, Rascunho, SaidaOferta
from athena.agentes.passo import Execucao
from athena.eventos.medicao import Medicao, Passo
from athena.ferramentas import contratos
from athena.ferramentas.chatwoot import avisos
from athena.ferramentas.chatwoot.travas import conferir_etiquetas
from tests.fluxo_falso import TEXTO, entrada, fala, mensagem
from tests.portas_falsas import PortasFalsas
from tests.test_passo_fluxo import Trilha
from tests.test_regras_fluxo import ACHADO, APROVADA, OFERTA, ajustar, avaliacao, classe, irritacao
from tests.test_regras_fluxo import TEXTO as RASCUNHO

TRECHO = contratos.TrechoConhecimento(titulo="Frete", texto="Prazo.", fonte="padroes.md")
GRAVADA = contratos.SaidaGravacao(gravados=["nota_privada"])
SEM_NOTA = contratos.SaidaGravacao(gravados=["ia_motivo"])
CALADA = contratos.SaidaGravacao(gravados=["ia_motivo", "etiqueta:athena-ai", "etiqueta:email"])


def classificada(lida, **campos):
    return contratos.SaidaClassificacao(classificacao=lida, custo_usd=0.01, **campos)


class ContextoFalso:
    def __init__(self, conversa=None, classificacao=None):
        self.entrada = conversa or entrada()
        self.saidas = {
            Passo.CLASSIFICACAO: classificada(classificacao or classe()),
            Passo.PEDIDO: ACHADO,
            Passo.RISCO: avaliacao(),
            Passo.CONHECIMENTO: contratos.SaidaConhecimento(trechos=[TRECHO]),
            Passo.OFERTA: SaidaOferta(oferta=OFERTA),
            Passo.REDACAO: RASCUNHO,
            Passo.CHECAGEM: APROVADA,
        }

    def ler(self, passo, tipo):
        assert isinstance(self.saidas[passo], tipo)
        return self.saidas[passo]


def rodar(nome, falsas=None, contexto=None):
    medicao = Medicao(passo=Passo.GUARDA, versao_catalogo="v3.4", conversa_id=77)
    etapas = Etapas((falsas or PortasFalsas()).portas)
    return asyncio.run(getattr(etapas, nome)(contexto or ContextoFalso(), medicao))


def test_guarda_barra_repetida_e_rajada():
    rajada = [mensagem(f"parte {i}", 0.5) for i in range(4)]
    casos = [([mensagem("outra", 5)], None), ([mensagem(minutos=5)], "duplicada")]
    for recentes, motivo in [*casos, (rajada, "rajada")]:
        saida = rodar("guarda", contexto=ContextoFalso(entrada(recentes=recentes)))
        assert (saida.barrada, saida.motivo) == (motivo is not None, motivo)


def test_sensor_recebe_a_conversa_sem_resumo_e_a_busca_recebe_tudo():
    falsas, conversa = PortasFalsas(), entrada(canal="sms", produto="Produto Inventado")
    for nome in ("classificacao", "pedido", "risco"):
        rodar(nome, falsas, ContextoFalso(conversa))

    falas, produto = conversa.falas, "Produto Inventado"
    lida = contratos.EntradaClassificacao(conversa_id=77, canal="sms", falas=falas, produto=produto)
    assert falsas.pedidos["classificar"] == falsas.pedidos["medir"] == [lida]
    assert falsas.pedidos["buscar_pedido"] == [conversa]


def lado_a_lado(**trocas):
    trilha = Trilha()
    execucao = Execucao("v3.4", trilha.anotar)
    ramos = Etapas(PortasFalsas(**trocas).portas).classificar_e_buscar(execucao)
    fluxo = Workflow(steps=[ramos], db=None, telemetry=False)
    asyncio.run(asyncio.wait_for(fluxo.arun(entrada()), 5))
    return execucao.falha, {m.passo.value: (m.tipo.value, m.completo()) for m in trilha}


def test_classificar_e_buscar_o_pedido_andam_ao_mesmo_tempo():
    barreira = asyncio.Barrier(2)

    async def juntos(resposta, _):
        await barreira.wait()
        return resposta

    lida = classificada(classe(), falha_do_submotivo="ErroModelo")
    esperam = {"classificar": partial(juntos, lida), "buscar_pedido": partial(juntos, ACHADO)}
    falha, eventos = lado_a_lado(**esperam)

    assert (falha, eventos["classificacao"][0]) == (None, "classificada")
    lido = {"motivo": "arrependimento", "submotivo": None, "provavel": None, "confianca": "alta"}
    esperado = lido | {"falhaDoSubmotivo": "ErroModelo", "custoUsd": 0.01}
    assert eventos["classificacao"][1].items() >= esperado.items()
    assert eventos["pedido"][0] == "pedido_buscado"
    achado = {"situacao": "encontrado", "pedidos": 1, "ficha": True}
    assert eventos["pedido"][1].items() >= achado.items()
    assert "AB12CD34" not in str(eventos)


def test_prazos_de_classificar_e_de_buscar():
    etapas = []
    Etapas(PortasFalsas().portas).classificar_e_buscar(SimpleNamespace(montar=etapas.append))

    assert [(e.passo.value, e.segundos) for e in etapas] == [("classificacao", 30), ("pedido", 40)]


def test_pedido_que_falha_nao_apaga_a_classificacao():
    falha, eventos = lado_a_lado(buscar_pedido=RuntimeError(TEXTO))

    assert str(falha) == "pedido:RuntimeError"
    assert [eventos[nome][0] for nome in ("classificacao", "pedido")] == ["classificada", "falhou"]


@pytest.mark.parametrize(
    ("minutos", "score"), [((90, 15, 0), 0.28), ((90, 20, 0), 0.31), ((90, 0), 0.28)]
)
def test_risco_conta_a_espera_do_cliente_desde_a_ultima_resposta(minutos, score):
    falas = [fala(minutos=m) for m in minutos] + [fala(minutos=40, autor="agente")]
    sem_resposta = [fala(minutos=m) for m in minutos]

    assert rodar("risco", contexto=ContextoFalso(entrada(falas=falas))).risco.score == score
    assert rodar("risco", contexto=ContextoFalso(entrada(falas=sem_resposta))).risco.score == 0.38


def test_conhecimento_procura_pela_mensagem_e_pelo_motivo_mesmo_so_provavel():
    falsas = PortasFalsas()
    provavel = classe("entrega_pedido", contratos.Confianca.A_CONFIRMAR)
    rodar("conhecimento", falsas, ContextoFalso(classificacao=provavel))

    [pedido] = falsas.pedidos["conhecimento"]
    assert (pedido.pergunta, pedido.motivo) == (TEXTO, "entrega_pedido")


def test_redator_recebe_o_caso_inteiro_e_escreve_tambem_em_motivo_de_uma_pessoa():
    falsas, contexto = PortasFalsas(), ContextoFalso()
    rodar("redacao", falsas, contexto)
    de_pessoa = rodar("redacao", falsas, ContextoFalso(classificacao=classe("saude")))

    assert (de_pessoa.texto, de_pessoa.sem_texto) == ("Dear customer, we can help.", None)
    [pedido, de_saude] = falsas.pedidos["redigir"]
    assert de_saude.classificacao == classe("saude")
    caso = {"pedido": ACHADO, "avaliacao": avaliacao(), "oferta": OFERTA, "trechos": [TRECHO]}
    assert pedido == PedidoDeTexto(entrada=contexto.entrada, classificacao=classe(), **caso)


def test_oferta_usa_as_recusas_e_conferencia_usa_canal_oferta_e_ficha():
    contexto = ContextoFalso(entrada(recusas_anteriores=1, canal="sms"))

    assert float(rodar("oferta", contexto=contexto).oferta.percentual) == 0.10
    casos = {"US$ 4.50": True, "US$ 100.00": True, "US$ 77.00": False, "a" * 1600: False}
    for texto, aprovada in casos.items():
        contexto.saidas[Passo.REDACAO] = Rascunho(texto=texto)
        assert rodar("checagem", contexto=contexto).aprovada == aprovada


def test_decisao_grava_uma_nota_privada_com_os_atributos_lidos():
    falsas, contexto = PortasFalsas(), ContextoFalso()

    decisao = rodar("decisao", falsas, contexto)

    assert (decisao.acao, decisao.motivo) == ("sugerida", "ok")
    [gravacao] = falsas.pedidos["gravar"]
    assert (gravacao.conversa_id, gravacao.mensagem_id) == (77, 900)
    assert gravacao.nota_privada.endswith("Dear customer, we can help.")
    lida = {"ia_motivo": "arrependimento", "ia_submotivo": None, "ia_confianca": "alta"}
    risco = {"ia_celula": "retencao", "ia_prioridade": "P3", "ia_risco": 0.28, "ia_irritacao": 2}
    assert gravacao.atributos == lida | risco | {"ia_pedidos": "AB12CD34"}
    assert (gravacao.etiquetas, gravacao.celula) == (["athena-ai", "email"], "retencao")
    assert "fraude" not in gravacao.nota_privada


def test_compra_nao_reconhecida_vai_para_a_fila_de_fraude_pela_etiqueta_e_pela_nota():
    falsas = PortasFalsas(gravar=[GravacaoRecusada(), GRAVADA])
    contexto = ContextoFalso(classificacao=classe("compra_nao_reconhecida"))

    rodar("decisao", falsas, contexto)

    for gravacao in falsas.pedidos["gravar"]:
        assert conferir_etiquetas(gravacao.etiquetas) is None
        assert gravacao.etiquetas == ["athena-ai", "ia-fraude", "email"]
        assert "\n- este caso é sempre de uma pessoa" in gravacao.nota_privada


def test_motivo_e_irritacao_que_nao_sairam_vao_vazios():
    falsas = PortasFalsas()
    contexto = ContextoFalso(classificacao=classe("ruido", contratos.Confianca.A_CONFIRMAR))
    contexto.saidas[Passo.RISCO] = avaliacao().model_copy(update={"irritacao": None})

    assert rodar("decisao", falsas, contexto).motivo == "sem_confianca"
    campos = falsas.pedidos["gravar"][0].atributos
    assert campos["ia_confianca"] == "a_confirmar"
    vazios = {chave for chave, valor in campos.items() if valor is None}
    assert vazios == {"ia_motivo", "ia_submotivo", "ia_irritacao"}


CONFIRMADO = "Motivo:** Arrependimento (motivo pessoal) (confirmado)"
PROVAVEL = "Motivo provável:** Arrependimento (motivo pessoal)"


SEM_LEITURA = "Motivo:** o agente não classificou esta conversa"


@pytest.mark.parametrize(
    ("confianca", "motivo", "do_jev", "gravada", "celula", "time", "linha"),
    [
        ("alta", "arrependimento", "sac", None, "sac", "sac", CONFIRMADO),
        ("alta", "arrependimento", None, None, "retencao", "retencao", CONFIRMADO),
        ("alta", "arrependimento", "sac", "bko", "bko", "bko", CONFIRMADO),
        ("a_confirmar", None, "bko", None, "bko", "sac", PROVAVEL),
        ("a_confirmar", None, None, "bko", "bko", "bko", PROVAVEL),
        ("a_confirmar", None, "bko", "retencao", "bko", "bko", PROVAVEL),
        ("indefinido", None, None, None, "sac", "sac", SEM_LEITURA),
        ("indefinido", None, None, "sac", "sac", "sac", SEM_LEITURA),
    ],
)
def test_so_move_com_motivo_na_faixa_alta_ou_celula_gravada_e_na_duvida_fica_no_sac(
    confianca, motivo, do_jev, gravada, celula, time, linha
):
    lida = classe(confianca=contratos.Confianca(confianca))
    falsas = PortasFalsas(medir=irritacao(2, celula=do_jev))
    contexto = ContextoFalso(entrada(celula_gravada=gravada), classificacao=lida)
    contexto.saidas[Passo.RISCO] = rodar("risco", falsas, contexto)

    rodar("decisao", falsas, contexto)

    [gravacao] = falsas.pedidos["gravar"]
    lidos = {"ia_motivo": motivo, "ia_confianca": confianca, "ia_celula": celula}
    assert gravacao.atributos.items() >= lidos.items()
    prioridade = "- **Prioridade:** P3 (sem ler: ameaça de disputa)"
    lidas = [f"- **{linha}", f"- **Célula:** {avisos.nome_da_celula(celula)}", prioridade]
    assert gravacao.nota_privada.splitlines()[3:6] == lidas
    assert gravacao.celula == time
    duvida = avisos.DUVIDA + avisos.NO_SAC in gravacao.nota_privada.splitlines()
    assert duvida is (motivo is None and time == "sac")


def test_jev_recebe_a_fala_sem_nome_email_e_telefone():
    texto = "Hi, I'm Ana Inventada, ana@x.com, +1 305 555 0199, order #123456789"
    conversa = entrada(falas=[fala(texto)], nome="Ana Inventada")

    [lida] = para_o_sensor(conversa).falas

    assert lida.texto == "Hi, I'm [NAME], [e-mail], [telefone], order #123456789"


@pytest.mark.parametrize("situacao", ["sem_chave", "sem_grupo_na_janela", "indisponivel"])
def test_busca_sem_pedido_nao_manda_ia_pedidos_e_o_anterior_fica(situacao):
    falsas, contexto = PortasFalsas(), ContextoFalso()
    contexto.saidas[Passo.PEDIDO] = ajustar(ACHADO, pedidos=[], situacao=situacao)

    rodar("decisao", falsas, contexto)

    [gravacao] = falsas.pedidos["gravar"]
    assert "ia_pedidos" not in gravacao.atributos


def test_duvida_no_sms_leva_o_aviso_sem_prometer_o_sac():
    lida = classe(confianca=contratos.Confianca("a_confirmar"))
    falsas = PortasFalsas(medir=irritacao(2))
    contexto = ContextoFalso(entrada(canal="sms"), classificacao=lida)
    contexto.saidas[Passo.RISCO] = rodar("risco", falsas, contexto)

    rodar("decisao", falsas, contexto)

    [gravacao] = falsas.pedidos["gravar"]
    linhas = gravacao.nota_privada.splitlines()
    assert (gravacao.celula, avisos.DUVIDA in linhas) == (None, True)
    assert any(linha.endswith("segue na fila do SMS") for linha in linhas)


@pytest.mark.parametrize(
    ("campos", "motivo", "etiqueta", "aviso"),
    [
        ({"canal": "sms"}, "entrega_pedido", "sms", "fora da Retenção segue na fila do SMS"),
        ({"tem_time": True}, "arrependimento", "email", "a conversa já tinha time quando foi lida"),
        ({"tem_agente": True}, "arrependimento", "email", "já tem um agente responsável"),
    ],
)
def test_conversa_de_sms_ou_que_ja_tem_time_nao_recebe_time(campos, motivo, etiqueta, aviso):
    falsas, contexto = PortasFalsas(), ContextoFalso(entrada(**campos))
    contexto.saidas[Passo.RISCO] = avaliacao(motivo)

    rodar("decisao", falsas, contexto)

    [gravacao] = falsas.pedidos["gravar"]
    assert (gravacao.etiquetas, gravacao.celula) == (["athena-ai", etiqueta], None)
    linha = gravacao.nota_privada.splitlines()[6]
    assert linha.startswith("- **Time:** ") and linha.endswith(aviso)


def test_conversa_de_sms_da_retencao_recebe_o_time_da_retencao():
    falsas, contexto = PortasFalsas(), ContextoFalso(entrada(canal="sms"))

    rodar("decisao", falsas, contexto)

    [gravacao] = falsas.pedidos["gravar"]
    assert (gravacao.etiquetas, gravacao.celula) == (["athena-ai", "sms"], "retencao")


@pytest.mark.parametrize(
    ("anterior", "mudou"),
    [("saude", "- motivo de Saúde para Ruído / Não é cliente"), ("ruido", None)],
)
def test_motivo_provavel_que_muda_gera_nota_e_o_mesmo_nao(anterior, mudou):
    lida = classe("ruido", contratos.Confianca.A_CONFIRMAR)
    falsas = PortasFalsas(lidos={"ia_motivo": anterior}, gravar=GRAVADA if mudou else CALADA)

    decisao = rodar("decisao", falsas, ContextoFalso(classificacao=lida))

    [gravacao] = falsas.pedidos["gravar"]
    assert (decisao.acao == "sem_mudanca") == (mudou is None)
    assert (gravacao.atributos["ia_motivo"], gravacao.leitura["ia_motivo"]) == (None, "ruido")
    nota = gravacao.nota_privada
    assert f"\n\n**🔄 O que mudou**\n{mudou}\n\n" in nota if mudou else nota is None


def test_nota_recusada_sai_de_novo_sem_texto_com_os_atributos_e_vai_para_uma_pessoa():
    falsas = PortasFalsas(gravar=[GravacaoRecusada(), GRAVADA])

    decisao = rodar("decisao", falsas)

    assert (decisao.acao, decisao.motivo) == ("devolvida_humano", "nota_recusada")
    assert ["Dear customer" in nota for nota in falsas.notas] == [True, False]
    inteira, cortada = falsas.pedidos["gravar"]
    assert (cortada.conversa_id, cortada.mensagem_id) == (77, 900)
    assert cortada.atributos == inteira.atributos != {}


@pytest.mark.parametrize(
    "respostas", [[SEM_NOTA], [GravacaoRecusada(), SEM_NOTA], [GravacaoRecusada()] * 3]
)
def test_sem_nota_gravada_nao_ha_sugestao(respostas):
    falsas = PortasFalsas(gravar=[*respostas])

    decisao = rodar("decisao", falsas)

    assert (decisao.acao, decisao.motivo) == ("devolvida_humano", "sem_nota")
    assert len(falsas.notas) == len(respostas)


def test_passada_sem_mudanca_com_atributos_recusados_nao_gera_nota():
    lida = classe("ruido", contratos.Confianca.A_CONFIRMAR)
    feita = contratos.SaidaGravacao(gravados=["etiqueta:athena-ai", "etiqueta:email"])
    respostas = [GravacaoRecusada(), GravacaoRecusada(), feita]
    falsas = PortasFalsas(lidos={"ia_motivo": "ruido"}, gravar=respostas)

    decisao = rodar("decisao", falsas, ContextoFalso(classificacao=lida))

    assert (decisao.acao, decisao.motivo) == ("sem_mudanca", "sem_confianca")
    assert falsas.notas == [None, None, None]
    cortada = falsas.pedidos["gravar"][2]
    assert (cortada.atributos, cortada.leitura["ia_motivo"]) == ({}, "ruido")


@pytest.mark.parametrize(
    "respostas", [[SEM_NOTA], [GravacaoRecusada(), contratos.SaidaGravacao(gravados=[])]]
)
def test_passada_sem_mudanca_com_etiqueta_de_canal_recusada_vai_para_uma_pessoa(respostas):
    lida = classe("ruido", contratos.Confianca.A_CONFIRMAR)
    falsas = PortasFalsas(lidos={"ia_motivo": "ruido"}, gravar=[*respostas])

    decisao = rodar("decisao", falsas, ContextoFalso(classificacao=lida))

    assert (decisao.acao, decisao.motivo) == ("devolvida_humano", "sem_etiqueta")
    assert falsas.pedidos["gravar"][-1].etiquetas == ["athena-ai", "email"]
    assert falsas.notas == [None] * len(respostas)


@pytest.mark.parametrize("numero", [0, -1, 2**63, "900", True])
def test_gravacao_so_aceita_numero_de_mensagem_que_cabe_no_banco(numero):
    assert contratos.EntradaGravacao(conversa_id=77).mensagem_id is None
    with pytest.raises(ValueError, match="mensagem_id"):
        contratos.EntradaGravacao(conversa_id=77, mensagem_id=numero)
