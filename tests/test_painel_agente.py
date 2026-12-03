import re
from datetime import UTC, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import text

from athena.api import auth, painel
from athena.api.app import app
from athena.config import settings as modulo_settings
from athena.config.banco import get_engine
from athena.config.painel import gravar_configuracao
from athena.eventos import alertas, custo
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento, listar, registrar
from tests import test_alertas, test_indicadores

banco_limpo, engine = test_alertas.banco_limpo, test_alertas.engine
entrar, visitante = test_indicadores.cliente, test_indicadores.visitante
precisa_banco, correio = test_indicadores.precisa_banco, test_alertas.correio
BOTAO = "/v1/agente/painel/teste-alerta"
ATRASAR = text("UPDATE athena.eventos SET em_utc = em_utc - :d WHERE conversa_id = :c")
INSERIR = text("INSERT INTO athena.eventos (conversa_id, tipo, em_utc) VALUES (:c, :t, :em)")


@pytest.fixture
def cliente(entrar, engine):
    app.dependency_overrides[get_engine] = lambda: engine
    return entrar


def medir(engine, conversa, gasto, duracao, dias=0):
    medicao = Medicao(
        passo=Passo.REDACAO, versao_catalogo="v3.4", conversa_id=conversa, contato_id=4
    )
    medicao.duracao_ms = duracao
    medicao.somar_ia(gasto, "typesafe/jev")
    gravar_medicao(engine, medicao)
    with engine.begin() as conexao:
        conexao.execute(ATRASAR, {"d": timedelta(days=dias), "c": conversa})


def semear(engine, conferencias):
    for conversa, gasto, duracao, dias in ((77, 0.4321, 1234, 0), (78, 50, 5000, 1), (79, 2, 9, 2)):
        medir(engine, conversa, gasto, duracao, dias)
    gravar_configuracao(engine, custo.CHAVE_FATURA, custo.Conferencias(dias=conferencias), "teste")
    medir(engine, 80, 4, 10)


def ficha(cliente):
    return re.search(r'name="token" value="(\w+)"', cliente.get("/v1/agente/painel").text)[1]


def test_numeros_no_padrao_brasileiro():
    assert painel.numero(1234567.891, 2) == "1.234.567,89"
    assert painel.dolar(0.0002, 4) == "US$ 0,0002"
    assert painel.numero(None) == painel.dolar(None) == "—"


@precisa_banco
def test_painel_vazio_abre_sem_inventar_numero_e_com_os_dois_temas(cliente):
    resposta = cliente.get("/v1/agente/painel")

    hoje, ontem = datetime.now(UTC).date(), datetime.now(UTC).date() - timedelta(days=1)
    assert resposta.status_code == 200
    assert resposta.headers["content-type"].startswith("text/html")
    assert resposta.text.count("Sem dado no período.") == 3
    assert "prefers-color-scheme:light" in resposta.text
    assert "Custo no OpenRouter</span><b>—</b>" in resposta.text
    assert "ilegíveis" not in resposta.text
    vazio = "</td><td>US$ 0,00</td><td>0</td><td>—</td><td>—</td><td>—</td><td>"
    assert f"{hoje:%d/%m/%Y}{vazio}Não conferido<" in resposta.text
    assert f'{ontem:%d/%m/%Y}{vazio}<span class="ruim">Não' in resposta.text


@precisa_banco
def test_painel_mostra_o_custo_os_passos_e_as_caras_de_hoje(cliente, engine):
    agora = datetime.combine(datetime.now(UTC).date(), time(10, 7), UTC)
    conferida = {"registradoUsd": 0.43, "openrouterUsd": 0.45, "chamadasSemCusto": 1}
    semear(engine, {agora.date(): custo.Conferencia(**conferida, bate=True, conferidoEm=agora)})
    registrar(engine, 81, TipoEvento.FALHOU, dados={"passo": "redacao", "semCusto": 2})

    pagina = cliente.get("/v1/agente/painel").text

    assert "Custo Registrado</span><b>US$ 4,43</b>" in pagina
    assert "Custo no OpenRouter às 10:07 UTC</span><b>US$ 0,45</b>" in pagina
    assert "Chamadas sem Custo</span><b>2</b>" in pagina
    assert "<td>redacao</td><td>4</td><td>1</td><td>1.234</td><td>4.623</td>" in pagina
    assert '<a href="/v1/agente/eventos?conversa=80">80</a></td><td>US$ 4,0000' in pagina
    assert "conversa=78" not in pagina


@precisa_banco
def test_caras_vem_da_mais_cara_e_param_em_vinte(cliente, engine):
    for conversa in range(1, 22):
        registrar(engine, conversa, TipoEvento.PASSO, dados={"custoUsd": conversa})

    pagina = cliente.get("/v1/agente/painel").text

    assert re.findall(r'conversa=(\d+)"', pagina) == [str(n) for n in range(21, 1, -1)]


@precisa_banco
def test_custo_por_dia_mostra_o_registrado_no_dia_e_o_da_conferencia(cliente, engine):
    agora = datetime.now(UTC)
    dias = [agora.date() - timedelta(days=n) for n in range(3)]
    base = {"chamadasSemCusto": 0, "conferidoEm": agora}
    conferencias = {
        dias[0]: custo.Conferencia(
            **base | {"chamadasSemCusto": 1}, registradoUsd=0.43, openrouterUsd=0.45, bate=True
        ),
        dias[1]: custo.Conferencia(
            **base | {"conferidoEm": datetime.combine(dias[1], time(10), UTC)},
            registradoUsd=1,
            openrouterUsd=3,
            bate=False,
        ),
        dias[2]: custo.Conferencia(
            **base | {"conferidoEm": datetime.combine(dias[2], time(23, 55), UTC)},
            registradoUsd=2,
            openrouterUsd=2,
            bate=True,
        ),
    }
    registrar(engine, 78, TipoEvento.PASSO, dados={"semCusto": 1})
    semear(engine, conferencias)

    pagina = cliente.get("/v1/agente/painel").text

    hoje, ontem, anteontem = (f"<td>{dia:%d/%m/%Y}</td>" for dia in dias)
    assert len(re.findall(r"<tr><td>\d\d/\d\d/\d{4}</td>", pagina)) == painel.DIAS == 14
    assert pagina.index(hoje) < pagina.index(ontem) < pagina.index(anteontem)
    assert (
        f"{hoje}<td>US$ 4,43</td><td>0</td><td>US$ 0,43</td><td>1</td><td>US$ 0,45</td>"
        '<td><span class="bom">Bate' in pagina
    )
    assert (
        f"{ontem}<td>US$ 50,00</td><td>1</td><td>US$ 1,00</td><td>0</td><td>US$ 3,00</td>"
        '<td><span class="ruim">Diverge</span> às 10:00 '
        '<span class="ruim">(dia incompleto)</span><' in pagina
    )
    assert (
        f"{anteontem}<td>US$ 2,00</td><td>0</td><td>US$ 2,00</td><td>0</td><td>US$ 2,00</td>"
        '<td><span class="bom">Bate</span> às 23:55</td>' in pagina
    )


@precisa_banco
def test_cartoes_contam_so_hoje(cliente, engine):
    inicio = datetime.combine(datetime.now(UTC).date(), time(), UTC)
    trilha = [
        (90, "recebida", 60),
        (90, "sugerida", 64),
        (91, "recebida", 120),
        (91, "falhou", 121),
        (91, "falhou", 122),
        (91, "devolvida_humano", 150),
        (92, "recebida", -60),
    ]
    with engine.begin() as conexao:
        for conversa, tipo, segundos in trilha:
            em = inicio + timedelta(seconds=segundos)
            conexao.execute(INSERIR, {"c": conversa, "t": tipo, "em": em})

    pagina = cliente.get("/v1/agente/painel").text

    for cartao, valor in (("Conversas Hoje", 2), ("Falhas Hoje", 2), ("Devolvidas ao Humano", 1)):
        assert f"{cartao}</span><b>{valor}</b>" in pagina
    assert "Latência p95 (s)</span><b>28,7</b>" in pagina


@precisa_banco
def test_painel_escapa_valor_e_nao_carrega_nada_de_fora(cliente, engine):
    registrar(engine, 1, TipoEvento.FALHOU, dados={"passo": "<script>x</script>"})

    resposta = cliente.get("/v1/agente/painel")

    assert "&lt;script&gt;x" in resposta.text
    assert "<script" not in resposta.text
    assert not re.search(r"https?://|src=|@import|url\(", resposta.text)
    assert "default-src 'none'" in resposta.headers["content-security-policy"]
    assert resposta.headers["cache-control"] == "no-store"
    assert resposta.headers["x-frame-options"] == "DENY"
    assert resposta.headers["x-content-type-options"] == "nosniff"


@precisa_banco
def test_painel_abre_com_conferencia_ilegivel(cliente, engine):
    test_alertas.estragar(engine, custo.CHAVE_FATURA, dias=1)

    resposta = cliente.get("/v1/agente/painel")

    assert resposta.status_code == 200
    assert "As conferências de custo guardadas estão ilegíveis." in resposta.text


@precisa_banco
def test_alertas_mostram_so_os_2_ultimos_dias_em_utc_e_o_erro_de_envio(cliente, engine):
    agora = datetime.now(UTC)
    enviado = (agora - timedelta(hours=1)).astimezone(timezone(timedelta(hours=-3)))
    enviados = {"falha:redacao": enviado, "falha:pedido": agora - timedelta(days=3)}
    estado = alertas.EstadoAlertas(varridoAte=agora, rodouEm=agora, enviados=enviados)
    estado.erroDeEnvio = "<b>x"
    gravar_configuracao(engine, alertas.CHAVE_ALERTAS, estado, "teste")

    pagina = cliente.get("/v1/agente/painel").text

    assert f"<td>falha:redacao</td><td>{enviado.astimezone(UTC):%d/%m/%Y %H:%M}</td>" in pagina
    assert "falha:pedido" not in pagina
    assert "O último alerta não foi enviado (&lt;b&gt;x)." in pagina
    assert f"<p>Última varredura em {agora:%d/%m %H:%M} UTC.</p>" in pagina


@precisa_banco
@pytest.mark.parametrize(
    ("estado", "aviso"),
    [
        ({"a": 1}, "O estado dos alertas (eventos.alertas) está ilegível."),
        (None, "A rotina de alertas ainda não rodou."),
        ({"varridoAte": "2026-11-28T10:00Z", "rodouEm": "2026-11-28T10:00Z"}, "desde 28/11 10:00"),
    ],
)
def test_alertas_avisam_estado_ilegivel_ausente_ou_rotina_parada(cliente, engine, estado, aviso):
    if estado:
        test_alertas.estragar(engine, alertas.CHAVE_ALERTAS, **estado)

    assert re.search(
        f'<p class="ruim">[^<]*{re.escape(aviso)}', cliente.get("/v1/agente/painel").text
    )


@precisa_banco
def test_so_a_rotina_grava_a_ultima_varredura(cliente, engine, correio):
    cliente.post(BOTAO, data={"token": ficha(cliente)}, follow_redirects=False)
    assert "A rotina de alertas ainda não rodou." in cliente.get("/v1/agente/painel").text

    alertas.avisar(engine, test_alertas.configuracao())

    rodou = test_alertas.estado(engine).rodouEm.astimezone(UTC)
    assert abs(datetime.now(UTC) - rodou) < timedelta(minutes=1)
    pagina = cliente.get("/v1/agente/painel").text
    assert f"<p>Última varredura em {rodou:%d/%m %H:%M} UTC.</p>" in pagina
    assert "teste_alerta" not in correio[-1].get_content()


@precisa_banco
def test_botao_avisa_uma_vez_por_minuto_e_nao_conta_como_falha(
    cliente, engine, correio, monkeypatch
):
    monkeypatch.setenv("ATHENA_SMTP_USUARIO", "athena@exemplo.com")
    monkeypatch.setenv("ATHENA_ADMINS", "chefe@gexcorp.com.br,dona@gexcorp.com.br")
    monkeypatch.setenv("ATHENA_ALERTA_EMAILS", "Plantao@gexcorp.com.br")
    modulo_settings.get_settings.cache_clear()
    token, hoje = ficha(cliente), datetime.now(UTC).date()

    resposta = cliente.post(BOTAO, data={"token": token}, follow_redirects=False)
    cliente.post(BOTAO, data={"token": token}, follow_redirects=False)

    assert (resposta.status_code, resposta.headers["location"]) == (303, "/v1/agente/painel")
    assert [(e.conversaId, e.tipo) for e in listar(engine)] == [(None, TipoEvento.FALHOU)]
    (mensagem,) = correio
    assert mensagem["To"] == "chefe@gexcorp.com.br"
    (linha,) = mensagem.get_content().splitlines()
    assert linha.startswith("- Passo teste_alerta: 1 falha(s) grave(s)")
    pagina = cliente.get("/v1/agente/painel").text
    assert "<td>falha:teste_alerta:grave</td>" in pagina and "<td>teste_alerta</td>" not in pagina
    assert "Falhas Hoje</span><b>0</b>" in pagina
    indicadores = cliente.get(f"/v1/agente/indicadores?de={hoje}&ate={hoje}").json()
    assert (indicadores["totais"]["falhas"], indicadores["porPasso"]) == (0, [])
    alertas.avisar(engine, modulo_settings.get_settings())
    assert correio[1]["To"] == "plantao@gexcorp.com.br"
    assert "conferido nenhuma vez" in correio[1].get_content()


@precisa_banco
@pytest.mark.parametrize(
    ("dados", "cabecalhos"),
    [({}, {}), ({"token": "outro"}, {}), (None, {"Sec-Fetch-Site": "same-site"}), ("Outro", {})],
)
def test_botao_recusa_pedido_sem_o_token_do_painel_ou_de_outro_site(
    cliente, engine, dados, cabecalhos
):
    outra = auth.emitir_sessao(modulo_settings.get_settings(), "chefe@gexcorp.com.br", "Outro")
    dados = {"token": ficha(cliente)} if dados is None else dados
    dados = {"token": painel.ficha(outra)} if dados == "Outro" else dados

    resposta = cliente.post(BOTAO, data=dados, headers=cabecalhos, follow_redirects=False)

    assert (resposta.status_code, listar(engine)) == (403, [])


@precisa_banco
def test_botao_nao_espera_nem_grava_com_outro_clique_em_andamento(cliente, engine):
    token = ficha(cliente)
    with engine.begin() as outro:
        outro.execute(text("SELECT pg_advisory_xact_lock(hashtext('painel.teste_alerta'))"))
        resposta = cliente.post(BOTAO, data={"token": token}, follow_redirects=False)

    assert (resposta.status_code, listar(engine)) == (303, [])


@precisa_banco
def test_aviso_que_estoura_vai_para_o_log_sem_o_texto_do_erro(cliente, monkeypatch, caplog):
    monkeypatch.setattr(painel, "avisar", lambda *_, **__: int("secreta"))

    resposta = cliente.post(BOTAO, data={"token": ficha(cliente)}, follow_redirects=False)

    assert resposta.is_redirect
    assert "Teste de alerta não rodou (ValueError)" in caplog.text
    assert "secreta" not in caplog.text
