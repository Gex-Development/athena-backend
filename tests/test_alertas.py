from datetime import timedelta
from functools import partial

import pytest
from sqlalchemy import create_engine, text

from athena.config.painel import gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.eventos import alertas
from athena.eventos.registro import TipoEvento, registrar
from tests import test_eventos

pytestmark, banco_limpo = test_eventos.precisa_banco, test_eventos.engine
DEPOIS = text(
    "UPDATE athena.eventos SET em_utc = (SELECT min(em_utc) FROM athena.eventos) + :t "
    "WHERE id > (SELECT min(id) FROM athena.eventos)"
)


def configuracao(**campos) -> Settings:
    base = {"admins": "chefe@exemplo.com,dona@exemplo.com", "smtp_usuario": "athena@exemplo.com"}
    return Settings(**base | campos)


@pytest.fixture
def engine(banco_limpo):
    limpar = text("DELETE FROM athena.configuracao WHERE chave LIKE 'eventos.%'")
    with banco_limpo.begin() as conexao:
        conexao.execute(limpar)
    yield banco_limpo
    with banco_limpo.begin() as conexao:
        conexao.execute(limpar)


class Caixa(list):
    falha = None

    def __call__(self, _, mensagem):
        return self.append(mensagem) or self.falha


@pytest.fixture
def correio(monkeypatch):
    monkeypatch.setattr(alertas, "entregar", caixa := Caixa())
    return caixa


def falhar(engine, vezes=1, conversa=77, **dados):
    dados = {"passo": "redacao", "erro": "TimeoutError", "grave": False} | dados
    for _ in range(vezes):
        registrar(engine, conversa, TipoEvento.FALHOU, dados=dados)


def estado(engine):
    return ler_configuracao(engine, alertas.CHAVE_ALERTAS, alertas.EstadoAlertas)


def atrasar(engine, minutos):
    tempo = timedelta(minutes=minutos)
    with engine.begin() as conexao:
        conexao.execute(text("UPDATE athena.eventos SET em_utc = em_utc - :t"), {"t": tempo})
    if atual := estado(engine):
        atual.varridoAte -= tempo
        atual.enviandoDesde = atual.enviandoDesde and atual.enviandoDesde - tempo
        atual.enviados = {chave: em - tempo for chave, em in atual.enviados.items()}
        gravar_configuracao(engine, alertas.CHAVE_ALERTAS, atual, "rotina")


def corpos(caixa):
    return [mensagem.get_content() for mensagem in caixa]


def test_tres_falhas_seguidas_ou_uma_grave_avisam_e_falha_velha_nao(engine, correio):
    falhar(engine, 3, passo="pedido")
    atrasar(engine, 16)
    falhar(engine, 2)
    alertas.avisar(engine, configuracao())
    assert correio == []
    falhar(engine, 2, conversa=None, passo="entrada", erro="ErroSemSaldo", grave=True)
    falhar(engine, passo="entrada")
    falhar(engine, conversa=None, passo="entrada", erro="ErroSemSaldo", grave=True)
    falhar(engine, conversa=78)
    alertas.avisar(engine, configuracao())
    assert correio[0]["To"] == "chefe@exemplo.com, dona@exemplo.com"
    (corpo,) = corpos(correio)
    assert corpo.startswith("- Passo entrada: 3 falha(s) grave(s) desde ")
    assert "Erro: ErroSemSaldo. Conversas: nenhuma.\n- Passo redacao: 3 falha(s) desde " in corpo
    assert corpo.endswith(" UTC. Erro: TimeoutError. Conversas: 78, 77.\n")
    atrasar(engine, 120)
    falhar(engine, conversa=201)
    atrasar(engine, 60)
    for conversa in (301, 302, 303):
        falhar(engine, conversa=conversa, erro="ErroZDR")
    alertas.avisar(engine, configuracao())
    (_, corpo) = corpos(correio)
    assert corpo.startswith("- Passo redacao: 3 falha(s) desde ")
    assert corpo.endswith(" UTC. Erro: ErroZDR. Conversas: 303, 302, 301.\n")
    assert alertas.exemplos([1, 2, 3, 4, 5, 5]) == "1, 2, 3, 4, 5"
    assert alertas.exemplos([1, 2, 3, 4, 5, 6]) == "1, 2, 3, 4, 5 e mais 1"


@pytest.mark.parametrize(("folga", "avisa"), [(0, True), (1, False)])
def test_tres_falhas_avisam_so_dentro_de_quinze_minutos(engine, correio, folga, avisa):
    falhar(engine, 3)
    with engine.begin() as conexao:
        conexao.execute(DEPOIS, {"t": alertas.JANELA + timedelta(seconds=folga)})
    alertas.avisar(engine, configuracao())
    assert len(correio) == avisa


@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize(("minutos", "emails"), [(59, 1), (61, 2)])
def test_causa_nova_calada_sai_quando_a_hora_vence(engine, correio, minutos, emails, grave):
    falhar(engine, 3 - 2 * grave, erro="ErroZDR", grave=grave)
    alertas.avisar(engine, configuracao())
    atrasar(engine, 10)
    falhar(engine, 3 - grave, conversa=78, erro="ErroSemSaldo", grave=grave)
    for passo in (35, minutos - 45, 0):
        alertas.avisar(engine, configuracao())
        atrasar(engine, passo)
    assert ["ErroZDR" in corpo for corpo in corpos(correio)] == [True, False][:emails]
    assert emails == 1 or f"{3 - grave} falha(s){' grave(s)' * grave} desde" in corpos(correio)[1]


@pytest.mark.parametrize("campos", [{}, {"admins": ""}, {"smtp_usuario": None}])
def test_alerta_nao_enviado_sai_quando_o_envio_volta(engine, correio, caplog, campos):
    correio.falha = "SemDestinatario" if campos else "SMTPAuthenticationError"
    falhar(engine, erro="ErroSemSaldo", grave=True)
    alertas.avisar(engine, configuracao(**campos))
    atrasar(engine, 20)
    alertas.avisar(engine, configuracao(**campos))
    assert (len(correio), estado(engine).erroDeEnvio) == (0 if campos else 2, correio.falha)
    assert "Alertas: falha:redacao:grave" in caplog.text
    assert ("Alerta não enviado (SMTPAuthenticationError)" in caplog.text) is (not campos)
    correio.falha = None
    alertas.avisar(engine, configuracao())
    alertas.avisar(engine, configuracao())
    assert "Passo redacao: 1 falha(s) grave(s)" in corpos(correio)[-1]
    assert (len(correio), estado(engine).erroDeEnvio) == (1 if campos else 3, None)


def test_alerta_usa_uma_conexao_so_e_outra_replica_nao_avisa_junto(engine, monkeypatch):
    sozinha, presos = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=1), []
    junto = partial(alertas.avisar, sozinha, configuracao())
    monkeypatch.setattr(
        alertas, "entregar", lambda *_: presos.append(sozinha.pool.checkedout()) or junto()
    )
    falhar(engine, 3)
    alertas.avisar(sozinha, configuracao())
    sozinha.dispose()
    assert (presos, estado(engine).enviandoDesde) == ([0], None)


@pytest.mark.parametrize(("minutos", "envia"), [(3 + 59 / 60, 0), (4, 1)])
def test_envio_interrompido_sai_de_novo_depois_da_reserva(engine, correio, minutos, envia):
    falhar(engine, 3)
    agora, problemas = alertas.reservar(engine)
    atrasar(engine, minutos)
    alertas.avisar(engine, configuracao())
    alertas.concluir(engine, agora, problemas, "OSError")
    assert (len(correio), estado(engine).erroDeEnvio) == (envia, None)
