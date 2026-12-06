from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from athena.agentes.redacao import Redator
from athena.conhecimento import carga
from athena.conhecimento.base import montar_base
from athena.conhecimento.edicao import (
    RegraApagada,
    RegraInvalida,
    apagar_regra,
    ler_historico,
    restaurar_regra,
    salvar_regra,
    voltar_ao_original,
)
from athena.conhecimento.padroes import Secao, padroes_etiquetados, secoes_dos_padroes
from athena.conhecimento.regras import juntar, regras_etiquetadas, secoes_atuais
from athena.eventos.medicao import Medicao, Passo
from athena.ferramentas.conhecimento import buscar_conhecimento
from athena.ferramentas.contratos import EntradaConhecimento
from tests import test_base_conhecimento, test_eventos
from tests.jev_falso import CATALOGO
from tests.test_ferramentas_do_agente import funcoes, usar
from tests.test_redacao_do_fluxo import Modelo, caso
from tests.test_redator import CERTA
from tests.test_redator_configuracao import CERTA as CONFIGURACAO
from tests.test_redator_configuracao import engine_com

base, engine = test_base_conhecimento.base, test_eventos.engine
Falso = test_base_conhecimento.Falso
PERGUNTA = EntradaConhecimento(pergunta="zarpelim")
NOVA = "Regra nova do painel"
DA_NOVA = "Aceite a troca-inventada em 45 dias."
GRAVADA = f"### {NOVA}\n\n{DA_NOVA}"
ANA, BIA = "ana@gex.test", "bia@gex.test"
GRAVAR = text(
    "INSERT INTO athena.regras (titulo, regra, alterado_por, apagada) "
    "VALUES (:titulo, :regra, 'ana@gex.test', :apagada)"
)


@pytest.fixture
def banco(engine):
    limpar = text("TRUNCATE athena.regras, athena.regras_historico")
    with engine.begin() as conexao:
        conexao.execute(limpar)
    yield engine
    with engine.begin() as conexao:
        conexao.execute(limpar)


def test_salva_vence_o_arquivo_apagada_sai_e_titulo_novo_entra_no_fim():
    a, b, c = Secao("A", "texto A"), Secao("B", "texto B"), Secao("C", "texto C")

    juntas = juntar([a, b, c], {"A": "novo A", "B": None, "D": "texto D"})

    assert juntas == (Secao("A", "novo A"), c, Secao("D", "texto D"))


@test_eventos.precisa_banco
def test_regra_do_banco_vale_na_busca_e_nas_etiquetas_da_carga(banco):
    pares = padroes_etiquetados()
    secao, apagada = pares[0][0], pares[1][0]
    editada = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    assert secoes_atuais(banco) is secoes_dos_padroes()
    assert buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos == []

    with banco.begin() as conexao:
        for titulo, regra, fora in (
            (secao.titulo, editada, False),
            (apagada.titulo, apagada.texto, True),
            (NOVA, GRAVADA, False),
        ):
            conexao.execute(GRAVAR, {"titulo": titulo, "regra": regra, "apagada": fora})

    achados = buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos
    assert [(trecho.titulo, trecho.texto) for trecho in achados] == [(secao.titulo, editada)]
    atuais = {s.titulo: s.texto for s in secoes_atuais(banco)}
    assert (atuais[secao.titulo], atuais[NOVA]) == (editada, GRAVADA)
    assert apagada.titulo not in atuais
    etiquetadas = regras_etiquetadas(banco)
    assert apagada.titulo not in {s.titulo for s, _ in etiquetadas}
    assert etiquetadas[-1][1].vale(motivo="saude", canal="sms", plataforma="outra")


def test_regra_salva_chega_a_ferramenta_do_chat_ao_redator_e_a_carga(monkeypatch):
    titulo = "Regras de ouro (prevalecem em qualquer conflito)"
    editada = f"## {titulo}\n\nZarpelim: aceite a devolução em 45 dias."
    banco = engine_com(CONFIGURACAO)
    banco.regras = [SimpleNamespace(titulo=titulo, regra=editada, apagada=False)]
    modelo, lidas = Modelo(CERTA), []
    http = httpx.Client(transport=httpx.MockTransport(modelo.responder))
    medicao = Medicao(passo=Passo.REDACAO, versao_catalogo="v3.4", conversa_id=77)
    ajustes = SimpleNamespace(log_level="WARNING", openrouter_api_key="chave")
    monkeypatch.setattr(carga, "get_settings", lambda: ajustes)
    monkeypatch.setattr(carga, "configurar_logs", lambda _: None)
    monkeypatch.setattr(carga, "get_engine", lambda: banco)
    monkeypatch.setattr(carga, "executar", lambda *partes: lidas.extend(partes[-1]) or 0)

    aberta = usar("buscar_conhecimento", funcoes(engine=banco), secoes=["regras de ouro"])
    Redator(banco, CATALOGO, "chave", http)(caso(), medicao)

    assert aberta["trechos"][0]["texto"] == editada
    assert "Zarpelim" in modelo.corpos[0]["messages"][0]["content"]
    assert carga.principal() == 0
    assert [secao.texto for secao, _ in lidas if secao.titulo == titulo] == [editada]


def na_base(montada):
    return {trecho.name: trecho.content for trecho in montada.vector_db.search("regra", limit=100)}


@test_eventos.precisa_banco
def test_regra_salva_vale_na_leitura_seguinte_e_toda_mudanca_fica_no_historico(banco, base):
    montada = base[0]
    pares = padroes_etiquetados()
    secao = pares[0][0]
    editada = f"{secao.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    assert carga.carregar_base(montada, pares) == []
    assert secoes_atuais(banco) is secoes_dos_padroes()
    assert buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos == []

    assert salvar_regra(banco, secao.titulo, editada, ANA, montada)
    assert salvar_regra(banco, f"**{NOVA}**", f"{DA_NOVA}\r\n", f" {BIA} ", montada)
    assert not salvar_regra(banco, secao.titulo, editada, BIA, montada)

    gravada = f"### {NOVA}\n\n{DA_NOVA}"
    achados = buscar_conhecimento(PERGUNTA, secoes_atuais(banco)).trechos
    assert [(trecho.titulo, trecho.texto) for trecho in achados] == [(secao.titulo, editada)]
    atuais = [(s.titulo, s.texto) for s in secoes_atuais(banco)]
    assert (secao.titulo, editada) in atuais and (NOVA, gravada) in atuais
    assert [texto for _, texto in atuais].count(pares[1][0].texto) == 1
    vetores = na_base(montada)
    assert len(vetores) == len(pares) + 1
    assert (vetores[secao.titulo], vetores[NOVA]) == (editada, gravada)
    assert regras_etiquetadas(banco)[-1][1].vale(motivo="saude", canal="sms", plataforma="outra")

    historico = ler_historico(banco)
    vistas = [(a.titulo, a.antes, a.depois, a.alterado_por) for a in historico]
    assert vistas == [(NOVA, None, gravada, BIA), (secao.titulo, secao.texto, editada, ANA)]
    agora = datetime.now(UTC)
    assert all(abs(agora - a.alterado_em) < timedelta(minutes=5) for a in historico)
    assert ler_historico(banco, NOVA) == historico[:1]


@test_eventos.precisa_banco
def test_secao_das_diretrizes_volta_do_painel_com_o_cabecalho_do_arquivo(banco):
    secoes = [s for s in secoes_dos_padroes() if s.titulo.startswith("Diretrizes · ")]
    editadas = [f"{s.texto.splitlines()[0]}\n\nZarpelim: aceite em 45 dias." for s in secoes]

    salvas = [salvar_regra(banco, s.titulo, t, ANA) for s, t in zip(secoes, editadas, strict=True)]

    assert len(secoes) > 20 and all(salvas)
    atuais = {secao.titulo: secao.texto for secao in secoes_atuais(banco)}
    assert [atuais[secao.titulo] for secao in secoes] == editadas
    with pytest.raises(RegraInvalida, match="título de outra regra"):
        salvar_regra(banco, secoes[1].titulo, editadas[2], ANA)


@test_eventos.precisa_banco
def test_regra_que_a_base_recusa_ou_sem_autor_nao_e_salva(banco, base):
    montada, motor = base
    pares = padroes_etiquetados()
    secao = pares[0][0]
    assert carga.carregar_base(montada, pares[:2]) == []
    fora = montar_base(motor, Falso(status=503).embedder(tentativas=1, limite=3))

    with pytest.raises(carga.SecaoNaoGravada):
        salvar_regra(banco, secao.titulo, "Texto que a base recusa.", ANA, fora)
    for titulo, texto, por in (
        (" ", "Texto.", ANA),
        (NOVA, " \n", ANA),
        (NOVA, "Texto.", " "),
        (NOVA, f"## {NOVA}\n", ANA),
    ):
        with pytest.raises(RegraInvalida):
            salvar_regra(banco, titulo, texto, por)

    assert ler_historico(banco) == []
    assert secoes_atuais(banco) is secoes_dos_padroes()
    assert na_base(montada)[secao.titulo] == secao.texto


@test_eventos.precisa_banco
def test_regra_apagada_sai_do_agente_e_restaurada_volta_com_o_historico(banco, base):
    montada = base[0]
    pares = padroes_etiquetados()
    secao = pares[0][0]
    assert carga.carregar_base(montada, pares) == []

    assert apagar_regra(banco, secao.titulo, ANA, montada)
    assert not apagar_regra(banco, secao.titulo, ANA, montada)
    with pytest.raises(RegraApagada):
        salvar_regra(banco, secao.titulo, "Texto novo.", ANA, montada)

    assert secao.titulo not in {atual.titulo for atual in secoes_atuais(banco)}
    assert secao.texto not in {atual.texto for atual in secoes_atuais(banco)}
    assert secao.titulo not in na_base(montada)

    assert restaurar_regra(banco, secao.titulo, BIA, montada)
    assert not restaurar_regra(banco, secao.titulo, BIA, montada)
    assert secoes_atuais(banco)[0] == secao
    assert na_base(montada)[secao.titulo] == secao.texto

    vistas = [(a.acao, a.antes, a.depois, a.alterado_por) for a in ler_historico(banco)]
    assert vistas == [("restaurar", None, secao.texto, BIA), ("apagar", secao.texto, None, ANA)]


@test_eventos.precisa_banco
def test_restaurar_secao_sem_edicao_volta_a_ler_o_arquivo_de_agora(banco, monkeypatch):
    secao, *resto = secoes_dos_padroes()
    assert apagar_regra(banco, secao.titulo, ANA)
    corrigida = Secao(secao.titulo, f"{secao.texto}\n\nCorreção do deploy.")
    for modulo in ("edicao", "regras"):
        lugar = f"athena.conhecimento.{modulo}.secoes_do_arquivo"
        monkeypatch.setattr(lugar, lambda *_: (corrigida, *resto))

    assert restaurar_regra(banco, secao.titulo, BIA)

    assert secoes_atuais(banco)[0] == corrigida
    with banco.connect() as conexao:
        assert conexao.execute(text("SELECT count(*) FROM athena.regras")).scalar() == 0
    assert ler_historico(banco)[0].depois == corrigida.texto


@test_eventos.precisa_banco
def test_texto_original_volta_o_arquivo_e_tira_as_regras_do_painel(banco, base):
    montada = base[0]
    pares = padroes_etiquetados()
    (primeira, _), (segunda, _), *_ = pares
    editada = f"{primeira.texto.splitlines()[0]}\n\nZarpelim: aceite a devolução em 45 dias."
    assert carga.carregar_base(montada, pares) == []
    assert salvar_regra(banco, primeira.titulo, editada, ANA, montada)
    assert apagar_regra(banco, segunda.titulo, ANA, montada)
    assert salvar_regra(banco, NOVA, DA_NOVA, ANA, montada)

    assert voltar_ao_original(banco, BIA, montada)
    assert not voltar_ao_original(banco, BIA, montada)

    assert secoes_atuais(banco) == secoes_dos_padroes()
    assert tuple(secoes_atuais(banco)) == tuple(secoes_dos_padroes())
    vetores = na_base(montada)
    assert NOVA not in vetores
    assert (vetores[primeira.titulo], vetores[segunda.titulo]) == (primeira.texto, segunda.texto)
    recentes = {(a.titulo, a.acao, a.alterado_por) for a in ler_historico(banco)[:3]}
    assert recentes == {
        (primeira.titulo, "editar", BIA),
        (segunda.titulo, "restaurar", BIA),
        (NOVA, "apagar", BIA),
    }
