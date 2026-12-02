import asyncio
import json
import logging
import threading
import time
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest

from athena.agentes.etapas import Etapas
from athena.agentes.medidor import contar, medido
from athena.agentes.nota import PEDIDO as SITUACOES
from athena.agentes.pedido import PRAZO, Buscador, Fontes
from athena.agentes.regras import pedido_incerto
from athena.eventos.medicao import Medicao, Passo
from athena.ferramentas.contratos import Rastreio, SaidaRastreio
from athena.fila import MAX_TENTATIVAS
from athena.ia.openrouter import ErroFormato, ErroModelo, ErroSemSaldo, ErroTempo
from athena.identificacao.pedidos import Item
from athena.lake.executor import FIM
from athena.sensor.jev import MODELO
from tests.fluxo_falso import AGORA, entrada, fala
from tests.jev_falso import JevFalso, escolha
from tests.lake_falso import T0, LakeFalso, grupo
from tests.portas_falsas import PortasFalsas
from tests.test_etapas_fluxo import ContextoFalso
from tests.test_resumo_do_pedido import VendasFalsas, venda

ANA = "ana@exemplo.com"
SEGREDO = "segredo-do-cliente"
COBRADO = {"comprado_em": T0, "cobrado_usd": Decimal("100"), "sem_taxas_usd": Decimal("90")}


class LakeCaido:
    def buscar(self, *_):
        raise RuntimeError(SEGREDO)

    rastreios = buscar


class LakeQueCai(LakeFalso):
    def buscar(self, chaves):
        if self.pedidos:
            raise RuntimeError(SEGREDO)
        return super().buscar(chaves)


class Rastreios:
    def rastreios(self, codigo, plataforma):
        return SaidaRastreio(rastreios=[Rastreio(codigo_rastreio=f"{plataforma}-{codigo}")])


def completo(codigo="AAAA1111", email=ANA, **campos):
    base = grupo(codigo, email, dias_antes=-50, codigos=campos.pop("codigos", None))
    itens = tuple(Item(codigo=c, **COBRADO) for c in base.codigos)
    return base.model_copy(update={"itens": itens} | campos)


def nova_medicao():
    return Medicao(passo=Passo.PEDIDO, versao_catalogo="v3.4", conversa_id=77)


def buscar(pedidos=None, conversa=None, jev=None, cliente=None, medicao=None, **fontes):
    sensor = (jev or JevFalso()).sensor()
    buscador = Buscador(Fontes(pedidos, **fontes), sensor, "chave", cliente)
    return buscador(conversa or entrada(), medicao or nova_medicao())


def test_sem_lake_a_busca_sai_indisponivel_sem_gastar_e_vai_para_uma_pessoa():
    medicao = nova_medicao()

    saida = buscar(medicao=medicao)

    assert (saida.situacao, saida.pedidos, medicao.chamadas_ia) == ("indisponivel", [], 0)
    assert pedido_incerto(saida)


def test_lake_fora_do_ar_sai_indisponivel_sem_mostrar_o_erro(caplog):
    with caplog.at_level(logging.DEBUG):
        assert buscar(LakeCaido()).situacao == "indisponivel"

    assert "RuntimeError" in caplog.text
    assert SEGREDO not in caplog.text


def test_pedido_achado_pelo_contato_traz_ficha_e_rastreio():
    saida = buscar(LakeFalso(completo()), rastreios=Rastreios())

    assert (saida.situacao, [p.codigo for p in saida.pedidos]) == ("encontrado", ["AAAA1111"])
    assert (saida.ficha.valor_cobrado_usd, saida.ficha.base_incompleta) == (Decimal("100"), False)
    assert [r.codigo_rastreio for r in saida.rastreios] == ["buygoods-AAAA1111"]
    assert not pedido_incerto(saida)


def test_ficha_rastreio_e_resumo_sao_consultados_ao_mesmo_tempo_no_prazo_da_busca():
    class Juntas(LakeFalso):
        def buscar(self, chaves):
            if self.pedidos:
                juntos.wait(5)
            return super().buscar(chaves)

    class RastreiosJuntos(Rastreios):
        def rastreios(self, codigo, plataforma):
            juntos.wait(5)
            vistos.append(FIM.get())
            return super().rastreios(codigo, plataforma)

    class VendasJuntas(VendasFalsas):
        def buscar(self, grupos, clientes):
            juntos.wait(5)
            return super().buscar(grupos, clientes)

    juntos, vistos, antes = threading.Barrier(3), [], time.monotonic()
    lake, vendas = Juntas(completo()), VendasJuntas()

    saida = buscar(lake, rastreios=RastreiosJuntos(), vendas=vendas)

    assert saida.ficha and saida.rastreios and saida.resumo
    assert not juntos.broken
    assert antes + PRAZO <= vistos[0] <= time.monotonic() + PRAZO


def test_codigo_incerto_nao_traz_ficha_nem_rastreio_e_pede_uma_pessoa():
    duas = completo(codigos=("AAAA1111", "BBBB2222"))

    saida = buscar(LakeFalso(duas), rastreios=Rastreios())

    assert (saida.situacao, saida.ficha, saida.rastreios) == ("encontrado", None, [])
    assert pedido_incerto(saida)


def test_ficha_rastreio_e_resumo_que_caem_nao_apagam_o_pedido(caplog):
    lake = LakeQueCai(completo())
    with caplog.at_level(logging.DEBUG):
        saida = buscar(lake, rastreios=LakeCaido(), vendas=LakeCaido())

    assert (len(saida.pedidos), saida.ficha, saida.rastreios, saida.resumo) == (1, None, [], None)
    assert saida.nao_consultados == ["ficha", "rastreio", "resumo"] and pedido_incerto(saida)
    assert SEGREDO not in caplog.text


@pytest.mark.parametrize("situacao", ["pedido_nao_achado", "dois_clientes"])
def test_rastreio_sem_pedido_ou_de_dois_clientes_sai_como_nao_consultado(situacao):
    class RastreiosIncertos:
        def rastreios(self, codigo, plataforma):
            return SaidaRastreio(situacao=situacao)

    saida = buscar(LakeFalso(completo()), rastreios=RastreiosIncertos())

    assert (saida.rastreios, saida.nao_consultados, bool(saida.ficha)) == ([], ["rastreio"], True)


def test_plataforma_em_branco_no_lake_deixa_a_ficha_e_o_rastreio_vazios():
    saida = buscar(LakeFalso(completo(gateway=" ")), rastreios=Rastreios())

    assert (len(saida.pedidos), saida.ficha, saida.rastreios) == (1, None, [])


def test_dois_pedidos_perguntam_o_vinculo_e_cada_pergunta_e_medida():
    jev = JevFalso(*[{"type": "noul", "noul": 0.9}] * 2)
    dois = LakeFalso(completo(), completo("BBBB2222", comprado_em=AGORA - timedelta(days=20)))
    medicao = nova_medicao()

    saida = buscar(dois, jev=jev, medicao=medicao)

    assert (len(saida.pedidos), saida.ficha) == (2, None)
    assert (medicao.chamadas_ia, medicao.custo_usd) == (2, pytest.approx(0.02))
    assert medicao.modelo == MODELO


def modelo_que_le(conteudo, custo=0.003):
    def responder(pedido):
        assert pedido.url.path == "/api/v1/chat/completions"
        assert json.loads(pedido.content)["provider"]["zdr"] is True
        escolhas = [{"message": {"content": json.dumps(conteudo)}, "finish_reason": "stop"}]
        corpo = {"choices": escolhas, "model": "autor/modelo", "usage": {"cost": custo}}
        return httpx.Response(200, json=corpo)

    return httpx.Client(transport=httpx.MockTransport(responder))


def test_sem_contato_no_lake_a_ia_le_os_identificadores_e_o_custo_e_medido():
    lidos = {"order_ids": [], "emails": ["bia@exemplo.com"], "phones": []}
    medicao = nova_medicao()
    lake = LakeFalso(completo(email="bia@exemplo.com"))

    saida = buscar(lake, cliente=modelo_que_le(lidos), medicao=medicao)

    assert [p.como_achou for p in saida.pedidos] == ["ia"]
    assert pedido_incerto(saida)
    assert (medicao.chamadas_ia, medicao.modelo) == (1, "autor/modelo")


def test_conversa_sem_nenhuma_chave_nao_consulta_o_lake():
    lake = LakeFalso(completo())
    vazia = entrada(email=None, telefone=None, falas=[fala(" ")])

    assert (buscar(lake, vazia).situacao, lake.pedidos) == ("sem_chave", [])


def test_resumo_do_pedido_so_chega_na_irritacao_e_fica_fora_da_classificacao():
    saida = buscar(LakeFalso(completo()), vendas=VendasFalsas(venda()))
    assert saida.resumo["identified"] is True
    assert "AAAA1111" not in str(saida.resumo) + repr(saida)
    falsas, contexto = PortasFalsas(), ContextoFalso()
    contexto.saidas[Passo.PEDIDO] = saida

    async def rodar():
        etapas = Etapas(falsas.portas)
        await etapas.classificacao(contexto, nova_medicao())
        await etapas.risco(contexto, nova_medicao())

    asyncio.run(rodar())
    assert falsas.pedidos["classificar"][0].resumo_pedido is None
    assert falsas.pedidos["medir"][0].resumo_pedido == saida.resumo


@pytest.mark.parametrize(
    ("falha", "chamadas"), [(ErroFormato, 1), (ErroModelo, 1), (ErroTempo, 0), (ErroSemSaldo, 0)]
)
def test_sensor_conta_a_chamada_que_pode_ter_sido_cobrada(monkeypatch, falha, chamadas):
    def falhar(*_, **__):
        raise falha("x")

    monkeypatch.setattr("athena.sensor.consulta.decidir_com_corte", falhar)
    medicao, sensor = nova_medicao(), JevFalso().sensor()

    with pytest.raises(falha):
        medido(sensor, medicao).abrir(77, {}).perguntar("C1")
    assert (medicao.chamadas_ia, medicao.sem_custo) == (chamadas, chamadas)


def test_passo_que_ja_terminou_nao_paga_outra_chamada():
    jev, medicao = JevFalso(escolha("x")), nova_medicao()
    with medicao:
        pass

    with pytest.raises(ErroTempo, match="já terminou"):
        medido(jev.sensor(), medicao).abrir(77, {}).perguntar("C1")
    assert (jev.pedidos, medicao.chamadas_ia) == ([], 0)


def test_sensor_respeita_o_fim_do_passo_e_para_depois_da_medicao_gravada():
    jev, medicao = JevFalso(escolha("x")), nova_medicao()
    with pytest.raises(ErroTempo):
        medido(jev.sensor(), medicao, time.monotonic()).abrir(77, {}).perguntar("C1")
    assert jev.pedidos == []

    medicao.evento_id = 1
    jev = JevFalso(httpx.Response(200, json={"answers": {"C1": {}}}))
    with pytest.raises((RuntimeError, ErroFormato)) as falha:
        medido(jev.sensor(), medicao).abrir(77, {}).perguntar("C1")
    assert falha.type is RuntimeError


def gasto_da(lida):
    return lida


def test_chamada_que_volta_troca_a_reserva_pelo_custo_informado():
    medicao = nova_medicao()

    assert contar(medicao, "pedido", lambda: (0.02, "usado"), gasto_da) == (0.02, "usado")

    assert (medicao.chamadas_ia, medicao.sem_custo) == (1, 0)
    assert (medicao.custo_usd, medicao.modelo) == (0.02, "usado")


@pytest.mark.parametrize("volta", [True, False])
def test_chamada_em_curso_quando_o_passo_acaba_fica_contada_uma_vez(volta):
    medicao, saiu, pode = nova_medicao(), threading.Event(), threading.Event()

    def chamar():
        saiu.set()
        pode.wait(5)
        if not volta:
            raise ErroModelo("x")
        return 0.02, "usado"

    def rodar():
        try:
            contar(medicao, "pedido", chamar, gasto_da)
        except ErroModelo:
            falhas.append(True)

    falhas = []
    with medicao:
        fio = threading.Thread(target=rodar)
        fio.start()
        assert saiu.wait(5)
    medicao.evento_id = 1
    pode.set()
    fio.join(5)

    assert falhas == [] if volta else [True]
    assert (medicao.chamadas_ia, medicao.sem_custo, medicao.custo_usd) == (1, 1, None)
    assert medicao.modelo == "pedido"


def test_falha_da_reserva_mede_o_custo_da_primeira_leitura():
    corpo = {"choices": [], "usage": {"cost": 0.003}}
    respostas = [httpx.Response(200, json=corpo), httpx.Response(402, json={})]
    http = httpx.Client(transport=httpx.MockTransport(lambda _: respostas.pop(0)))
    medicao = nova_medicao()

    with pytest.raises(ErroSemSaldo):
        buscar(LakeFalso(), cliente=http, medicao=medicao)

    assert (medicao.chamadas_ia, medicao.custo_usd, medicao.sem_custo) == (1, 0.003, 0)


@pytest.mark.parametrize("texto", ["quero ajuda", "ou bia@exemplo.com"])
def test_modelo_fora_volta_a_fila_e_na_ultima_tentativa_o_fluxo_segue_sem_pedido(caplog, texto):
    def fora():
        return httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(400)))

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ErroModelo):
            buscar(LakeFalso(), entrada(falas=[fala(texto)]), cliente=fora())
        conversa = entrada(tentativa=MAX_TENTATIVAS, falas=[fala(texto)])
        saida = buscar(LakeFalso(), conversa, cliente=fora())

    assert (saida.situacao, pedido_incerto(saida)) == ("indisponivel", True)
    assert "ErroModelo" in caplog.text and ANA not in caplog.text


@pytest.mark.parametrize(("erro", "chamadas"), [("x", 1), ("max_tokens_exceeded", 0)])
def test_modelo_fora_mantem_o_pedido_do_texto_e_nao_conta_o_que_nao_cobra(erro, chamadas):
    http = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(400, text=erro)))
    lake, medicao = LakeFalso(completo(email="bia@exemplo.com")), nova_medicao()
    conversa = entrada(falas=[fala("ou bia@exemplo.com")])

    assert buscar(lake, conversa, cliente=http, medicao=medicao).situacao == "encontrado"
    assert (medicao.chamadas_ia, medicao.sem_custo) == (chamadas, chamadas)


def test_contato_que_nao_esta_no_lake_nao_vira_conversa_sem_contato_na_nota():
    lidos = {"order_ids": [], "emails": [], "phones": []}

    saida = buscar(LakeFalso(completo(email="bia@exemplo.com")), cliente=modelo_que_le(lidos))

    assert (saida.situacao, saida.pedidos) == ("sem_chave", [])
    assert SITUACOES[saida.situacao].startswith("nenhuma compra achada pelos dados da conversa")


@pytest.mark.parametrize("com_vinculo", [True, False])
def test_busca_que_gastou_o_prazo_no_lake_nao_chama_a_ia(monkeypatch, com_vinculo):
    monkeypatch.setattr("athena.agentes.pedido.PRAZO", 0.0)
    dois = [completo(), completo("BBBB2222", comprado_em=AGORA - timedelta(days=20))]
    jev, medicao = JevFalso(), nova_medicao()

    with pytest.raises(ErroTempo):
        buscar(LakeFalso(*dois if com_vinculo else []), jev=jev, medicao=medicao)

    assert (jev.pedidos, medicao.chamadas_ia) == ([], 0)
