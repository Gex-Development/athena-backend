import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from functools import partial

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from athena.config.painel import gravar_configuracao, ler_configuracao
from athena.config.settings import Settings
from athena.eventos import alertas, custo, registro
from athena.eventos.registro import TipoEvento, registrar
from tests import test_eventos

pytestmark, banco_limpo = test_eventos.precisa_banco, test_eventos.engine
DEPOIS = text(
    "UPDATE athena.eventos SET em_utc = (SELECT min(em_utc) FROM athena.eventos) + :t "
    "WHERE id > (SELECT min(id) FROM athena.eventos)"
)
TEXTO = "quero o dinheiro de volta"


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


def fechar(engine, dias=1, hora=time(23, 45), **campos):
    dia = datetime.now(UTC).date() - timedelta(days=dias)
    base = {"registradoUsd": 0, "openrouterUsd": 0, "chamadasSemCusto": 0, "bate": True}
    conferida = custo.Conferencia(
        **base | campos, conferidoEm=datetime.combine(dia, hora or time(), UTC)
    )
    guardadas = custo.Conferencias(dias={dia: conferida} if hora else {})
    gravar_configuracao(engine, custo.CHAVE_FATURA, guardadas, "rotina")


@pytest.fixture(autouse=True)
def ontem_conferido(engine):
    fechar(engine)


def estragar(engine, chave, **valor):
    sql = "INSERT INTO athena.configuracao (chave, valor) VALUES (:c, CAST(:v AS jsonb)) "
    sql += "ON CONFLICT (chave) DO UPDATE SET valor = EXCLUDED.valor"
    with engine.begin() as conexao:
        conexao.execute(text(sql), {"c": chave, "v": json.dumps(valor or {"dias": 1})})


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
    agora, problemas = alertas.reservar(engine, configuracao())
    atrasar(engine, minutos)
    alertas.avisar(engine, configuracao())
    alertas.concluir(engine, agora, problemas, "OSError")
    assert (len(correio), estado(engine).erroDeEnvio) == (envia, None)


@pytest.mark.parametrize("etapa", [alertas.reservar, alertas.concluir])
def test_trava_dos_alertas_presa_alem_do_prazo_desiste_sem_gravar(engine, monkeypatch, etapa):
    monkeypatch.setattr(alertas, "PRAZO_DA_TRAVA", "1s")
    falhar(engine, 3)
    agora, problemas = alertas.reservar(engine, configuracao())
    argumentos = (configuracao(),) if etapa is alertas.reservar else (agora, problemas, None)
    with ThreadPoolExecutor() as fios, engine.begin() as dona:
        dona.execute(alertas.TRAVAR, {"trava": alertas.CHAVE_ALERTAS})
        with pytest.raises(OperationalError, match="lock timeout"):
            fios.submit(etapa, engine, *argumentos).result(5)
    assert estado(engine).enviandoDesde == agora


def test_comum_nao_cala_a_grave_do_mesmo_passo_mesmo_com_a_rotina_fora(engine, correio):
    falhar(engine, 3)
    alertas.avisar(engine, configuracao())
    falhar(engine, erro="ErroSemSaldo", grave=True)
    atrasar(engine, 30)
    alertas.avisar(engine, configuracao())
    assert "Passo redacao: 1 falha(s) grave(s)" in corpos(correio)[1]


@pytest.mark.parametrize(
    ("desfecho", "dados", "avisa"),
    [
        (None, {}, True),
        (TipoEvento.FALHOU, {"passo": "pedido"}, True),
        (TipoEvento.PASSO, {"passo": "pedido"}, True),
        (TipoEvento.PASSO, {"passo": "decisao"}, False),
        (TipoEvento.SUGERIDA, {}, False),
        (TipoEvento.SUGERIDA, {"fila": 2}, False),
        (TipoEvento.SUGERIDA, {"fila": 1}, True),
        (TipoEvento.ENVIADA, {}, False),
        (TipoEvento.BARRADA_FLOOD, {}, False),
        (TipoEvento.DEVOLVIDA_HUMANO, {}, False),
    ],
)
def test_mensagem_sem_desfecho_avisa_mesmo_sem_falha(engine, correio, desfecho, dados, avisa):
    registrar(engine, 77, TipoEvento.SUGERIDA)
    registrar(engine, 77, TipoEvento.RECEBIDA, dados={"fila": 2})
    atrasar(engine, 16)
    registrar(engine, 99, TipoEvento.RECEBIDA)
    if desfecho:
        registrar(engine, 77, desfecho, dados=dados)
    alertas.avisar(engine, configuracao())
    assert any("sem desfecho" in c and "Conversas: 77." in c for c in corpos(correio)) is avisa


def test_mensagem_agrupada_so_tem_desfecho_quando_quem_a_atendeu_tem(engine):
    registrar(engine, 77, TipoEvento.RECEBIDA, dados={"fila": 1})
    agrupada = {"passo": "entrada", "acao": "agrupada", "fila": 1, "atendidaPela": 2}
    registrar(engine, 77, TipoEvento.PASSO, dados=agrupada)
    registrar(engine, 77, TipoEvento.DEVOLVIDA_HUMANO, dados={"fila": 3})
    atrasar(engine, 16)
    agora = datetime.now(UTC)
    with engine.connect() as conexao:
        assert len(alertas.achar_paradas(conexao, agora, agora, {})) == 1
    registrar(engine, 77, TipoEvento.DEVOLVIDA_HUMANO, dados={"fila": 2})
    with engine.connect() as conexao:
        assert alertas.achar_paradas(conexao, agora, agora, {}) == []


def test_paradas_saem_juntas_e_no_maximo_uma_vez_por_hora(engine, correio):
    enviados = []
    for conversa in range(100, 124):
        registrar(engine, conversa, TipoEvento.RECEBIDA)
        alertas.avisar(engine, configuracao())
        enviados.append(len(correio))
        atrasar(engine, 5)
    atrasar(engine, 25)
    alertas.avisar(engine, configuracao())
    assert (enviados[2:4], len(correio)) == ([0, 1], 3)
    assert [c.split(" conversa(s) ")[0] for c in corpos(correio)] == ["- 1", "- 12", "- 11"]


def test_grave_avisada_nao_volta_quando_a_chave_dela_vence(engine, correio):
    registrar(engine, 77, TipoEvento.RECEBIDA)
    atrasar(engine, 11)
    falhar(engine, erro="ErroZDR", grave=True)
    for minutos in [5] + [60] * 47 + [57, 0]:
        alertas.avisar(engine, configuracao())
        atrasar(engine, minutos)
    assert ["ErroZDR" in corpo for corpo in corpos(correio)] == [True, False]


def test_alerta_espera_o_correio_voltar_mesmo_depois_de_dias(engine, correio):
    correio.falha = "OSError"
    falhar(engine, 3)
    registrar(engine, 77, TipoEvento.RECEBIDA)
    alertas.avisar(engine, configuracao())
    atrasar(engine, 3 * 24 * 60)
    fechar(engine, 2, openrouterUsd=80.0, bate=False)
    correio.falha = None
    alertas.avisar(engine, configuracao())
    assert "- 1 conversa(s) sem desfecho há mais de 15 min" in corpos(correio)[1]
    assert "OpenRouter US$ 80.00" in corpos(correio)[1]
    antes = datetime.now(UTC).date() - timedelta(days=3)
    assert f"Custo de {antes:%d/%m} conferido nenhuma vez" in corpos(correio)[1]


def test_custo_que_nao_bate_avisa_uma_vez_e_so_do_dia_fechado(engine, correio):
    custo.conferir_fatura(engine, configuracao(), lambda _: 3.0)
    alertas.avisar(engine, configuracao())
    assert correio == []
    fechar(engine, hora=time(23, 50), chamadasSemCusto=2, openrouterUsd=80.0, bate=False)
    alertas.avisar(engine, configuracao())
    atrasar(engine, 1440)
    alertas.avisar(engine, configuracao())
    corpo = "".join(corpos(correio))
    assert corpo.count(" diverge: ") == 1
    assert (
        "US$ 0.00 (2 chamada(s) sem custo), OpenRouter US$ 80.00, conferido às 23:50 UTC" in corpo
    )


@pytest.mark.parametrize(
    ("hora", "visto"), [(time(23, 30), None), (time(10), "só até 10:00 UTC"), (None, "nenhuma vez")]
)
def test_dia_sem_conferencia_ou_conferido_em_parte_avisa(engine, correio, hora, visto):
    fechar(engine, hora=hora)
    alertas.avisar(engine, configuracao())
    assert len(correio) == (visto is not None)
    assert visto is None or f"conferido {visto}; veja se a rotina" in corpos(correio)[0]


def test_dia_sem_conferencia_avisa_uma_vez_mesmo_com_a_rotina_rodando(engine, correio):
    fechar(engine, hora=None)
    for _ in range(23):
        alertas.avisar(engine, configuracao())
        atrasar(engine, 61)
    assert len(correio) == 1


@pytest.mark.parametrize("chave", [alertas.CHAVE_ALERTAS, custo.CHAVE_FATURA])
def test_valor_ilegivel_no_banco_nao_cala_o_alerta_de_falha(engine, correio, caplog, chave):
    estragar(engine, chave)
    falhar(engine, 3)
    alertas.avisar(engine, configuracao())
    alertas.avisar(engine, configuracao())
    (corpo,) = corpos(correio)
    assert "Passo redacao: 3 falha(s)" in corpo
    assert ("(eventos.fatura) estão ilegíveis" in corpo) is ("fatura" in chave)
    assert ("Estado dos alertas ilegível" in caplog.text) is ("alertas" in chave)


def test_relogio_que_volta_nao_pula_falha_nem_com_o_correio_fora(engine, correio):
    futuro = datetime.now(UTC) + timedelta(hours=2)
    guardado = alertas.EstadoAlertas(varridoAte=futuro, enviados={"falha:redacao": futuro})
    gravar_configuracao(engine, alertas.CHAVE_ALERTAS, guardado, "rotina")
    correio.falha = "OSError"
    falhar(engine, 3)
    alertas.avisar(engine, configuracao())
    assert estado(engine).varridoAte <= datetime.now(UTC)
    atrasar(engine, 20)
    alertas.avisar(engine, configuracao())
    assert ["3 falha(s)" in corpo for corpo in corpos(correio)] == [True, True]


@pytest.mark.parametrize("hora", ["0001-01-01T00:00:00Z", "0001-01-01T00:00:00+14:00"])
def test_hora_absurda_guardada_nao_derruba_o_alerta(engine, correio, hora):
    estragar(engine, alertas.CHAVE_ALERTAS, varridoAte=hora)
    falhar(engine, 3)
    alertas.avisar(engine, configuracao())
    assert len(correio) == 1


def test_hora_do_email_sai_em_utc_mesmo_com_o_banco_em_outro_fuso(engine, correio):
    fuso = create_engine(engine.url, connect_args={"options": "-c timezone=America/Sao_Paulo"})
    falhar(engine, 3)
    alertas.avisar(fuso, configuracao())
    fuso.dispose()
    assert f"desde {datetime.now(UTC):%d/%m %H}:" in corpos(correio)[0]


def test_erro_inesperado_no_envio_fica_guardado_sem_o_valor(engine, monkeypatch, caplog):
    senha = "señal"

    def entregar(*_):
        senha.encode("ascii")

    monkeypatch.setattr(alertas, "entregar", entregar)
    falhar(engine, 3)
    alertas.avisar(engine, configuracao())
    assert (estado(engine).erroDeEnvio, estado(engine).enviados) == ("UnicodeEncodeError", {})
    assert "Alerta não enviado (UnicodeEncodeError)" in caplog.text
    assert senha not in caplog.text


def test_email_nao_leva_texto_mesmo_com_evento_sujo(engine, correio, monkeypatch):
    monkeypatch.setattr(registro, "preparar", json.dumps)
    falhar(engine, 3, passo=TEXTO, erro=TEXTO)
    alertas.avisar(engine, configuracao())
    assert TEXTO not in corpos(correio)[0] + str(estado(engine))
    assert "Passo desconhecido" in corpos(correio)[0]
