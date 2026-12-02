import re
from datetime import UTC, datetime, time, timedelta

import pytest
from sqlalchemy import text

from athena.api import painel
from athena.api.app import app
from athena.config.banco import get_engine
from athena.config.painel import gravar_configuracao
from athena.eventos import custo
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.registro import TipoEvento, registrar
from tests import test_alertas, test_indicadores

banco_limpo, engine = test_alertas.banco_limpo, test_alertas.engine
entrar, visitante = test_indicadores.cliente, test_indicadores.visitante
precisa_banco = test_indicadores.precisa_banco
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
    assert resposta.text.count("Sem dado no período.") == 2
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
