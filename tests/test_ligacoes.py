import asyncio
import logging
import threading
from typing import get_args

import pytest

from athena.agentes import ligacoes
from athena.agentes.fluxo import criar_fluxo
from athena.agentes.ligacoes import Ligador, com_prazo
from athena.agentes.modelos import GravacaoIncerta, GravacaoRecusada
from athena.agentes.passo import Execucao
from athena.agentes.pedido import PRAZO
from athena.agentes.redacao import PRAZO_DA_FICHA
from athena.config.settings import Settings
from athena.eventos.medicao import Passo
from athena.ferramentas.chatwoot.escrita import NotaIncerta
from athena.ferramentas.chatwoot.gravar import PRAZO_DA_GRAVACAO
from athena.ferramentas.chatwoot.travas import MotivoTrava, TravaChatwoot
from athena.ferramentas.contratos import EntradaGravacao
from athena.ferramentas.planilhas import ficha
from athena.redator.redator import ESPERA_POR_TENTATIVA, TENTATIVAS
from athena.worker import PRAZO_DO_FLUXO
from tests.planilhas_falsas import CAMPOS, AbaFalsa, Planilhas
from tests.portas_falsas import PortasFalsas

NOTA = "nota-inventada"
REDUZ_A_NOTA = {"atributo_desconhecido", "atributo_invalido", "dado_pessoal", "nota_invalida"}


def rodar(funcao, segundos=5.0):
    return asyncio.run(com_prazo(funcao, segundos, lambda *args: ("sem_tempo", *args))(1, 2))


def test_porta_no_prazo_devolve_a_propria_resposta():
    assert rodar(lambda *args: ("feito", *args)) == ("feito", 1, 2)


def test_porta_que_passa_do_prazo_responde_pela_saida_sem_tempo():
    pode = threading.Event()
    threading.Timer(0.5, pode.set).start()

    assert rodar(lambda *_: pode.wait(5), 0.05) == ("sem_tempo", 1, 2)


def test_tempo_esgotado_dentro_da_ferramenta_sobe_como_falha():
    def falhar(*_):
        raise TimeoutError

    with pytest.raises(TimeoutError):
        rodar(falhar)


def test_parada_no_meio_da_porta_nao_vira_resposta():
    pode, saidas = threading.Event(), []

    async def parar():
        porta = com_prazo(lambda: pode.wait(5), 5, lambda: saidas.append("sem_tempo"))
        tarefa = asyncio.create_task(porta())
        await asyncio.sleep(0.05)
        tarefa.cancel()
        pode.set()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    asyncio.run(parar())
    assert saidas == []


def test_prazos_de_dentro_acabam_antes_do_passo():
    segundos = {}

    class Espia(Execucao):
        def montar(self, etapa):
            segundos[etapa.passo] = etapa.segundos
            return super().montar(etapa)

    criar_fluxo(PortasFalsas().portas, Espia("v3.4", None))

    assert PRAZO < ligacoes.PRAZO_DO_PEDIDO < segundos[Passo.PEDIDO]
    redacoes = PRAZO_DA_FICHA + TENTATIVAS * ESPERA_POR_TENTATIVA
    assert redacoes < ligacoes.PRAZO_DA_REDACAO < segundos[Passo.REDACAO]
    juntos = min(segundos[Passo.CLASSIFICACAO], segundos[Passo.PEDIDO])
    assert sum(segundos.values()) - juntos < PRAZO_DO_FLUXO
    assert segundos[Passo.DECISAO] > 2 * PRAZO_DA_GRAVACAO
    assert segundos[Passo.GUARDA] > PRAZO_DA_GRAVACAO


def test_ficha_do_redator_so_existe_com_as_planilhas_configuradas():
    base = Planilhas(ficha.ferramenta)
    base.ligar("1" + "a" * 30, "Base", AbaFalsa("Catálogo", ["Product"], ["A"]))
    campos = {"database_url": "postgresql://u:s@h/db"}

    buscar = ligacoes.ficha_com(Settings(**campos, **CAMPOS), base.engine, base.google.http)

    assert buscar is not None and buscar("A") == ""
    assert ligacoes.ficha_com(Settings(**campos), base.engine, None) is None


def test_nota_que_nao_se_sabe_se_saiu_e_gravacao_incerta(monkeypatch, caplog):
    def duvidar(*_):
        raise NotaIncerta

    monkeypatch.setattr(ligacoes, "gravar_com", duvidar)
    with pytest.raises(GravacaoIncerta):
        Ligador(None, None, None).gravar(EntradaGravacao(conversa_id=77, nota_privada=NOTA))
    assert "conversa 77" in caplog.text and NOTA not in caplog.text


@pytest.mark.parametrize("motivo", get_args(MotivoTrava.__value__))
def test_cada_recusa_do_chatwoot_tem_um_desfecho(monkeypatch, caplog, motivo):
    def recusar(*_):
        raise TravaChatwoot(motivo)

    monkeypatch.setattr(ligacoes, "gravar_com", recusar)
    entrada = EntradaGravacao(conversa_id=77, mensagem_id=900, nota_privada=NOTA)
    ligador = Ligador(None, None, None)

    if motivo == "mensagem_publica":
        with pytest.raises(GravacaoIncerta):
            ligador.gravar(entrada)
    elif motivo in REDUZ_A_NOTA:
        with pytest.raises(GravacaoRecusada):
            ligador.gravar(entrada)
    else:
        assert ligador.gravar(entrada).gravados == []
    [aviso] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert motivo in aviso.getMessage() and NOTA not in aviso.getMessage()
