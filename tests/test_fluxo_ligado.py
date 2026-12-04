import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text

from athena.agentes import ligacoes
from athena.agentes.ligacoes import ligar
from athena.agentes.nota import CORTADA, RASTREIO_NAO_CONSULTADO
from athena.agentes.pedido import Fontes
from athena.agentes.redacao import SEM_RESPOSTA
from athena.config.painel import gravar_configuracao
from athena.config.settings import Settings, get_settings
from athena.eventos.alertas import achar_paradas
from athena.eventos.registro import TipoEvento, listar
from athena.identificacao.pedidos import Item as ItemVendido
from athena.redator.configuracao import CHAVE, ConfiguracaoRedator
from athena.redator.oferta import em_centavos
from athena.worker import Oficina
from tests.chatwoot_falso import CLIENTE, Chatwoot, conversa, mensagem
from tests.jev_falso import CATALOGO
from tests.lake_falso import LakeFalso, grupo
from tests.openrouter_falso import OpenRouterFalso
from tests.test_entrada_chatwoot import SEGREDO, carga
from tests.test_redator import INVENTADO, PORTUGUES, resposta
from tests.test_redator_configuracao import CERTA as CONFIGURACAO
from tests.test_rota_eventos import entrar
from tests.test_webhook import cliente, engine, entregar
from tests.test_worker import ler, precisa_banco
from tests.test_worker_laco import trabalhar_ate

__all__ = ["cliente", "engine"]
pytestmark = precisa_banco
FALA = "Where is my order? I want to know when it arrives."
TITULO = "🧠 **Classificação inicial · Athena**\n\n**📝 Resumo do caso**\n"
RESPOSTA = "\n\n**💬 Resposta sugerida**\n"
SEM_SUGESTAO = RESPOSTA + "- a Athena não sugeriu resposta desta vez"
CITADO = (
    "```\nHello, Mr. Sample! I found your order and I will take care\nof it for you.\n"
    "\u00a0\nHelena Prado\n```"
)
ACHADO = "\n\n**📦 Pedido**\n- **Pedido:** produto-x\n- **Número do pedido:** AAAA1111\n"
SEM_BASE = "\n\n**📦 Pedido**\n- **Pedido:** não consultado, a base de pedidos está fora"
CLASSIFICACAO = "\n\n**📋 Classificação**\n"
ENTREGA = "Entrega & Pedido recebido › Não chegou / atraso / rastreio"
BAIXA = "\n- **Prioridade:** 3 — baixa, sem urgência"
QUANDO = datetime.fromtimestamp(1_790_000_000, UTC)
PEDIDO = grupo("AAAA1111", CLIENTE).model_copy(
    update={
        "comprado_em": QUANDO - timedelta(days=10),
        "itens": (
            ItemVendido(
                codigo="AAAA1111",
                comprado_em=QUANDO - timedelta(days=10),
                cobrado_usd=Decimal("100"),
                sem_taxas_usd=Decimal("90"),
            ),
        ),
    }
)
TEXTO_DA_OFERTA = (
    "```resposta\nHello, Mr. Sample! I can offer you a refund of 5% of the product value of "
    "US$ 90.00, which is US$ 4.50.\n\nHelena Prado\n```\n\n"
    "```resposta\nOlá, Sr. Sample! Posso oferecer um reembolso de 5% do valor do produto de "
    "US$ 90,00, ou seja, US$ 4,50.\n\nHelena Prado\n```"
)
TRILHA = {"recebida": 1, "classificada": 1, "pedido_buscado": 1, "passo": 6}


class Cenario:
    def __init__(self, engine, ia=None, fontes=None, escrita=True, times="", **campos):
        self.engine, self.ia = engine, ia or OpenRouterFalso()
        contato = {"id": 12, "name": "Daniel Sample", "email": CLIENTE, "phone_number": None}
        meta = {"channel": "Channel::Email", "sender": contato}
        base = {"meta": meta, "custom_attributes": {}, "labels": []}
        self.chatwoot = Chatwoot([conversa(77, **base | campos)])
        self.chatwoot.mensagens[77] = [self.do_cliente(900)]
        self.settings = Settings(
            papel="worker",
            database_url="postgresql://u:s@127.0.0.1:1/nada",
            chatwoot_api_url="https://chat.exemplo.com",
            chatwoot_conta=1,
            chatwoot_api_token="token-inventado",
            chatwoot_caixas="62,63",
            chatwoot_caixas_atendimento="62",
            chatwoot_escrita=escrita,
            chatwoot_times=times,
            openrouter_api_key="chave-inventada",
        )
        fontes = Fontes(LakeFalso(PEDIDO)) if fontes is None else fontes
        self.ligacoes = ligar(self.settings, engine, fontes, self.ia.http, self.chatwoot.http)

    def do_cliente(self, numero, texto=FALA):
        return mensagem(numero, conversation_id=77, content=texto)

    def atender(self, *estados):
        alvo = Oficina(self.engine, self.settings.caixas_de_atendimento, self.ligacoes)
        esperados = [(estado,) for estado in estados or ("concluida",)]
        trabalhar_ate(alvo, lambda: ler(self.engine, "estado") == esperados)

    @property
    def notas(self):
        return [m["content"] for m in self.chatwoot.mensagens[77] if m["private"]]

    @property
    def escritas(self):
        return [recurso for recurso, _ in self.chatwoot.corpos()]


@pytest.fixture
def banco(engine, monkeypatch):
    monkeypatch.setattr("athena.fila.ESPERAS", (0, 0, 0))
    with engine.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.chatwoot_notas, athena.chatwoot_gravacoes"))
        conexao.execute(text("TRUNCATE athena.cortes, athena.leituras_do_sensor"))
    gravar_configuracao(engine, CHAVE, ConfiguracaoRedator(**CONFIGURACAO), "teste")
    yield engine
    with engine.begin() as conexao:
        conexao.execute(text("DELETE FROM athena.configuracao WHERE chave = :c"), {"c": CHAVE})


@pytest.fixture
def sem_vazamento(banco, caplog, capfd):
    with caplog.at_level(logging.DEBUG), caplog.at_level(logging.DEBUG, logger="athena"):
        yield
    saida = capfd.readouterr()
    eventos = "".join(str(e) for e in listar(banco, limite=200))
    registros = "".join(map(logging.Formatter().format, caplog.get_records("call")))
    for onde in (eventos, saida.out, saida.err, registros):
        for dado in (FALA, CLIENTE, "Daniel", "AAAA1111", "chave-inventada", "token-inventado"):
            assert dado not in onde


def mandar(cliente, numero=900, **mudancas):
    return entregar(cliente, carga(id=numero, content=FALA, **mudancas))


def motivos(engine):
    return [e.dados.get("motivo") for e in listar(engine) if e.tipo.value == "devolvida_humano"]


def pela_rota(cliente, monkeypatch):
    monkeypatch.setenv("ATHENA_ADMINS", "chefe@gexcorp.com.br")
    get_settings.cache_clear()
    cliente.app.dependency_overrides.pop(get_settings)
    entrar(cliente, "chefe@gexcorp.com.br")
    resposta = cliente.get("/v1/agente/eventos", params={"conversa": 77})
    get_settings.cache_clear()
    return resposta


def test_da_entrega_assinada_a_uma_nota_privada_com_a_trilha_na_rota(
    cliente, banco, sem_vazamento, monkeypatch
):
    cenario = Cenario(banco, times="sac=3")
    assert mandar(cliente).json() == {"status": "ok"}

    cenario.atender()

    [nota] = cenario.notas
    assert nota.startswith(TITULO)
    assert f"{ACHADO}- **Valor:** US$ 100.00\n" in nota
    assert f"\n- **Rastreio:** {RASTREIO_NAO_CONSULTADO}{CLASSIFICACAO}" in nota
    motivo = f"{CLASSIFICACAO}- **Motivo:** {ENTREGA} (confirmado)"
    assert nota.endswith(f"{motivo}{BAIXA}{RESPOSTA}{CITADO}")
    publicas = [m for m in cenario.chatwoot.mensagens[77] if m["message_type"] == 1]
    assert [m["private"] for m in publicas] == [True]
    assert cenario.escritas == ["custom_attributes", "labels", "assignments", "messages"]
    gravada = cenario.chatwoot.conversas[77]
    assert gravada["custom_attributes"]["ia_motivo"] == "entrega_pedido"
    assert (gravada["labels"], gravada["meta"]["team"]) == (["athena-ai", "email"], {"id": 3})
    assert cenario.ia.perguntas == ["A4", "A5", "C1", "C2_entrega_pedido_recebido", "CEL"]

    resposta = pela_rota(cliente, monkeypatch)
    assert resposta.status_code == 200
    itens = resposta.json()["itens"]
    tipos = [item["tipo"] for item in reversed(itens)]
    assert (tipos[0], tipos[-1], len(tipos)) == ("recebida", "sugerida", 10)
    assert {tipo: tipos.count(tipo) for tipo in TRILHA} == TRILHA
    passos = {i["dados"].get("passo") for i in itens}
    esperados = "guarda classificacao pedido risco conhecimento oferta redacao checagem decisao"
    assert passos - {None} == set(esperados.split())
    assert sum(i["dados"].get("custoUsd", 0) for i in itens) == pytest.approx(0.09)
    medidos = [i for i in itens[:-1] if i["dados"].get("passo") != "entrada"]
    assert all(i["duracaoMs"] is not None and i["versaoCatalogo"] == "v3.4" for i in medidos)
    assert FALA not in resposta.text and CLIENTE not in resposta.text


def test_reenvio_da_mesma_mensagem_nao_cria_segunda_nota(cliente, banco, sem_vazamento):
    cenario = Cenario(banco)
    mandar(cliente)
    cenario.atender()
    chamadas = len(cenario.ia.corpos)

    assert mandar(cliente).status_code == 200
    cenario.atender()

    assert (len(cenario.notas), len(cenario.ia.corpos)) == (1, chamadas)


def test_item_que_volta_depois_da_nota_no_chatwoot_nao_escreve_de_novo(
    cliente, banco, sem_vazamento
):
    cenario = Cenario(banco)
    mandar(cliente)
    cenario.atender()
    with banco.begin() as conexao:
        conexao.execute(
            text(
                "UPDATE athena.fila SET estado = 'pendente', nota_em = NULL, gravando_em = NULL, "
                "disponivel_em = now()"
            )
        )

    cenario.atender()

    assert len(cenario.notas) == 1
    assert ler(banco, "tentativas") == [(2,)]


def test_caixa_fora_da_lista_nao_entra_na_fila(cliente, banco):
    cenario = Cenario(banco)
    fora = {"inbox": {"id": 63}, "conversation": {"id": 77, "inbox_id": 63}}

    assert mandar(cliente, **fora).status_code == 200

    assert ler(banco) == []
    assert (listar(banco), cenario.chatwoot.pedidos) == ([], [])


def test_assinatura_errada_nao_entra_na_fila(cliente, banco):
    Cenario(banco)

    recusada = entregar(cliente, **{"X-Chatwoot-Signature": f"sha256={SEGREDO}"})

    assert (recusada.status_code, ler(banco)) == (401, [])


def test_sem_lake_o_fluxo_segue_e_a_nota_diz_que_o_pedido_nao_foi_consultado(
    cliente, banco, sem_vazamento
):
    cenario = Cenario(banco, fontes=Fontes())
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert nota.startswith(TITULO) and f"{SEM_BASE}{CLASSIFICACAO}" in nota
    assert nota.endswith(RESPOSTA + CITADO)
    assert motivos(banco) == ["pedido"]
    assert "não encontrado" in cenario.ia.redacoes[0]["messages"][1]["content"]


def test_redator_fora_volta_a_fila_e_termina_em_uma_nota_sem_texto(cliente, banco, sem_vazamento):
    cenario = Cenario(banco, OpenRouterFalso(textos=[500] * 4))
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert nota.endswith(SEM_SUGESTAO + f" (faltou dado para escrever: {SEM_RESPOSTA})")
    assert ler(banco, "tentativas, falha_passo, falha_erro") == [(4, "redacao", "ErroModelo")]
    assert motivos(banco) == ["falta_dado"]


def test_redator_que_trava_na_ultima_tentativa_vira_nota_e_a_chamada_em_curso_entra_no_gasto(
    cliente, banco, sem_vazamento, monkeypatch
):
    class OpenRouterPreso(OpenRouterFalso):
        def escrever(self):
            pode.wait(5)
            return super().escrever()

    pode = threading.Event()
    monkeypatch.setattr(ligacoes, "PRAZO_DA_REDACAO", 0.3)
    cenario = Cenario(banco, OpenRouterPreso())
    mandar(cliente)
    with banco.begin() as conexao:
        conexao.execute(text("UPDATE athena.fila SET tentativas = 3"))
    threading.Timer(3, pode.set).start()

    cenario.atender()

    [nota] = cenario.notas
    assert nota.endswith(SEM_SUGESTAO + f" (faltou dado para escrever: {SEM_RESPOSTA})")
    [redacao] = [e for e in listar(banco) if e.dados.get("passo") == "redacao"]
    assert (redacao.dados["chamadasIa"], redacao.dados["semCusto"]) == (1, 1)
    assert redacao.dados["modelo"] == CONFIGURACAO["modelo"]


def test_texto_reprovado_duas_vezes_termina_em_nota_com_o_problema(cliente, banco, sem_vazamento):
    ruim = "```resposta\nOnly one block.\n```"
    cenario = Cenario(banco, OpenRouterFalso(textos=[ruim, ruim]))
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert nota.endswith(SEM_SUGESTAO + " (o texto não passou na conferência)")
    assert "Only one block" not in nota
    assert motivos(banco) == ["checagem"]


def test_oferta_sai_da_tabela_com_a_base_da_ficha(cliente, banco, sem_vazamento):
    ia = OpenRouterFalso("Arrependimento (motivo pessoal)", textos=[TEXTO_DA_OFERTA])
    cenario = Cenario(banco, ia)
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    oferta = f"\n- **Oferta:** 5%, US$ {em_centavos(Decimal('4.50'))}"
    citado = (
        "```\nHello, Mr. Sample! I can offer you a refund of 5% of the\n"
        "product value of US$ 90.00, which is US$ 4.50.\n\u00a0\nHelena Prado\n```"
    )
    assert nota.endswith(oferta + RESPOSTA + citado)
    assert "which is US$ 4.50" in nota


@pytest.mark.parametrize(
    ("dias", "outro", "motivo"),
    [(60, "", None), (61, "", "oferta"), (10, " Cancel order CD34EF56.", "pedido")],
)
def test_oferta_fora_da_garantia_ou_de_outro_pedido_vai_a_uma_pessoa(
    cliente, banco, dias, outro, motivo
):
    comprado = {"comprado_em": QUANDO - timedelta(days=dias)}
    vendido = PEDIDO.itens[0].model_copy(update=comprado)
    pedido = PEDIDO.model_copy(update={"itens": (vendido,)} | comprado)
    ia = OpenRouterFalso("Arrependimento (motivo pessoal)")
    cenario = Cenario(banco, ia, fontes=Fontes(LakeFalso(pedido)))
    cenario.chatwoot.mensagens[77] = [cenario.do_cliente(900, FALA + outro)]
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    pessoa = ", precisa de uma pessoa" if motivo else ""
    assert f"\n- **Oferta:** 5%, US$ 4.50{pessoa}\n" in nota
    assert motivos(banco) == ([motivo] if motivo else [])


def test_motivo_de_saude_vai_sempre_a_uma_pessoa_com_o_texto_sugerido(
    cliente, banco, sem_vazamento
):
    saude = next(m.opcao for m in CATALOGO.motivos if m.codigo == "saude")
    cenario = Cenario(banco, OpenRouterFalso(saude))
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert "\n- **Motivo:** Saúde › Remédio que já toma (confirmado)\n" in nota
    assert nota.endswith(RESPOSTA + CITADO)
    assert (len(cenario.ia.redacoes), motivos(banco)) == (2, ["so_humano"])


def test_escrita_desligada_nunca_escreve_no_chatwoot(cliente, banco, sem_vazamento):
    cenario = Cenario(banco, escrita=False)
    mandar(cliente)

    cenario.atender()

    assert (cenario.notas, cenario.escritas) == ([], [])
    assert motivos(banco) == ["sem_nota"]


@pytest.mark.parametrize("campos", [{"labels": ["humano"]}, {"inbox_id": 63}])
def test_conversa_protegida_ou_movida_de_caixa_nao_recebe_nada(cliente, banco, campos):
    cenario = Cenario(banco, **campos)
    mandar(cliente)

    cenario.atender("morta" if "inbox_id" in campos else "concluida")

    assert (cenario.notas, cenario.escritas) == ([], [])


@pytest.mark.parametrize(
    ("campos", "texto"),
    [
        ({}, f"{FALA} Ref sslm48h-1"),
        ({"additional_attributes": {"mail_subject": "Fwd: GMT48H"}}, FALA),
        ({"custom_attributes": {"celula_48h_codigo": "RCV48H"}}, FALA),
        ({"labels": ["time-48h"]}, FALA),
        ({"labels": ["Produto-Inventado"]}, FALA),
    ],
)
def test_conversa_da_48h_para_na_guarda_sem_gastar_ia_e_sem_escrita(
    cliente, banco, monkeypatch, campos, texto
):
    monkeypatch.setenv("ATHENA_CHATWOOT_ETIQUETAS_48H", "produto-inventado")
    cenario = Cenario(banco, **campos)
    cenario.chatwoot.mensagens[77] = [cenario.do_cliente(900, texto)]
    mandar(cliente)

    cenario.atender()

    assert (cenario.notas, cenario.escritas, cenario.ia.corpos) == ([], [], [])
    assert motivos(banco) == ["celula_48h"]
    assert listar(banco)[0].dados["passo"] == "guarda"
    depois = datetime.now(UTC) + timedelta(hours=1)
    with banco.connect() as conexao:
        assert achar_paradas(conexao, depois, depois, {}) == []


def test_nota_com_dado_pessoal_sai_reduzida_e_sem_o_texto(cliente, banco):
    ruim = resposta(f"{INVENTADO} Write to {CLIENTE}.", PORTUGUES).conteudo
    cenario = Cenario(banco, OpenRouterFalso(textos=[ruim, ruim]))
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert CLIENTE not in nota and "47 bottles" not in nota and "Resumo do caso" not in nota
    assert nota.endswith(RESPOSTA + CORTADA)
    assert motivos(banco) == ["nota_recusada"]


def test_falta_com_dado_pessoal_nao_entra_na_nota(cliente, banco):
    texto = f"FALTA: o pedido de {CLIENTE}"
    cenario = Cenario(banco, OpenRouterFalso(textos=[texto]))
    mandar(cliente)

    cenario.atender()

    [nota] = cenario.notas
    assert CLIENTE not in nota
    assert nota.endswith(SEM_SUGESTAO + " (faltou dado para escrever)")
    assert motivos(banco) == ["falta_dado"]


def test_mensagem_repetida_em_dez_minutos_e_barrada_antes_de_gastar(cliente, banco):
    cenario = Cenario(banco)
    cenario.chatwoot.mensagens[77] = [cenario.do_cliente(899), cenario.do_cliente(900)]
    mandar(cliente)

    cenario.atender()

    assert (cenario.notas, cenario.ia.corpos) == ([], [])
    assert listar(banco)[0].tipo.value == "barrada_flood"


def test_classificacao_nao_espera_a_busca_do_pedido(cliente, banco):
    class LakeLento(LakeFalso):
        def buscar(self, chaves):
            limite = time.monotonic() + 5
            while "C1" not in cenario.ia.perguntas and time.monotonic() < limite:
                time.sleep(0.01)
            vistas.append("C1" in cenario.ia.perguntas)
            return super().buscar(chaves)

    vistas = []
    cenario = Cenario(banco, fontes=Fontes(LakeLento(PEDIDO)))
    mandar(cliente)

    cenario.atender()

    assert vistas[0] is True


def test_lake_que_trava_nao_derruba_o_fluxo_nem_repete_o_que_ja_foi_pago(
    cliente, banco, sem_vazamento, monkeypatch
):
    class LakePreso(LakeFalso):
        def buscar(self, chaves):
            pode.wait(5)
            return super().buscar(chaves)

    pode = threading.Event()
    monkeypatch.setattr(ligacoes, "PRAZO_DO_PEDIDO", 0.3)
    cenario = Cenario(banco, fontes=Fontes(LakePreso(PEDIDO)))
    mandar(cliente)
    threading.Timer(3, pode.set).start()

    cenario.atender()

    [nota] = cenario.notas
    assert f"{SEM_BASE}{CLASSIFICACAO}" in nota
    assert (motivos(banco), ler(banco, "tentativas")) == (["pedido"], [(1,)])
    assert cenario.ia.perguntas == ["A4", "A5", "C1", "C2_entrega_pedido_recebido", "CEL"]


@pytest.mark.parametrize("perdida", [False, True])
@pytest.mark.parametrize("antes", [0, 3])
def test_nota_que_saiu_publica_para_o_item_com_alerta_grave_e_nao_sai_de_novo(
    cliente, banco, perdida, antes
):
    cenario = Cenario(banco)
    normal = cenario.chatwoot.escrever

    def publicar(caminho, corpo):
        feito = normal(caminho, corpo | ({"private": False} if "private" in corpo else {}))
        if perdida and "private" in corpo:
            raise httpx.ReadTimeout("x")
        return feito

    cenario.chatwoot.escrever = publicar
    mandar(cliente)
    with banco.begin() as conexao:
        conexao.execute(text(f"UPDATE athena.fila SET tentativas = {antes}"))

    cenario.atender("morta")

    assert ler(banco, "tentativas, falha_erro") == [(antes + 1, "GravacaoIncerta")]
    assert cenario.escritas == ["custom_attributes", "labels", "messages"]
    assert motivos(banco) == ["gravacao_incerta"]
    graves = [e.dados["grave"] for e in listar(banco, tipo=TipoEvento.FALHOU)]
    assert True in graves
