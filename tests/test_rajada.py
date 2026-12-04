import asyncio
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from athena.agentes.etapas import Etapas
from athena.config.settings import Settings
from athena.eventos.medicao import Medicao, Passo, gravar_medicao
from athena.eventos.rajada import contato_em_rajada
from athena.ferramentas.regras import rajada_de_conversas, remetente_de_sistema
from tests import test_eventos
from tests.fluxo_falso import AGORA
from tests.portas_falsas import PortasFalsas
from tests.test_etapas_fluxo import ContextoFalso, rodar

engine, precisa_banco = test_eventos.engine, test_eventos.precisa_banco
CONFIG = SimpleNamespace(rajada_conversas_hora=3, rajada_conversas_dia=99)
FOLGADA = SimpleNamespace(rajada_conversas_hora=4, rajada_conversas_dia=99)
ATRASAR = text(
    "UPDATE athena.eventos SET em_utc = now() - make_interval(mins => :minutos) "
    "WHERE conversa_id = :conversa AND id = (SELECT max(id) FROM athena.eventos)"
)


def abertas(*minutos):
    return {conversa: AGORA - timedelta(minutes=m) for conversa, m in enumerate(minutos, 1)}


def ver(engine, conversa, minutos, contato=12):
    medicao = Medicao(
        passo=Passo.GUARDA, versao_catalogo="v1", conversa_id=conversa, contato_id=contato
    )
    gravar_medicao(engine, medicao)
    with engine.begin() as conexao:
        conexao.execute(ATRASAR, {"conversa": conversa, "minutos": minutos})


def test_rajada_comeca_no_limite_e_so_a_primeira_conversa_da_janela_passa():
    na_hora, no_dia = abertas(50, 40, 30, 20), abertas(*range(600, 60, -60))

    assert rajada_de_conversas(9, AGORA, na_hora, 5, 99)
    assert not rajada_de_conversas(9, AGORA, na_hora, 6, 99)
    assert not rajada_de_conversas(1, AGORA, na_hora, 5, 99)
    assert rajada_de_conversas(4, AGORA, na_hora, 4, 99)
    assert not rajada_de_conversas(9, AGORA, abertas(70, 65, 61, 20), 5, 99)
    assert rajada_de_conversas(10, AGORA, no_dia, 99, 10)
    assert not rajada_de_conversas(10, AGORA, no_dia, 99, 11)
    assert not rajada_de_conversas(10, AGORA, abertas(*range(1500, 960, -60)), 99, 10)


def test_remetente_de_sistema_casa_por_endereco_ou_dominio():
    sistemas = Settings(database_url="postgresql://u:s@h/db", _env_file=None).sistemas

    for email in (
        "Pedidos@LogicallCS.io",
        "a@mail.logicallcs.io",
        "noreply@clickbank.com",
        "ana@clickbank.com",
    ):
        assert remetente_de_sistema(email, sistemas)
    for email in (None, "", "ana@exemplo.com", "a@naologicallcs.io"):
        assert not remetente_de_sistema(email, sistemas)
    for invalida in ("com", "ana@", "a b@c.com"):
        with pytest.raises(ValidationError):
            Settings(database_url="postgresql://u:s@h/db", remetentes_de_sistema=invalida)


def test_guarda_barra_a_rajada_do_contato_e_deixa_o_remetente_de_sistema_de_fora():
    falsas = PortasFalsas(em_rajada=True, teto_estourou=True)
    saida = rodar("guarda", falsas)

    assert (saida.barrada, saida.motivo) == (True, "rajada_contato")
    assert (len(falsas.pedidos["em_rajada"]), falsas.pedidos["teto_estourou"]) == (1, [])

    vistos = []
    portas = replace(falsas.portas, de_sistema=lambda email: vistos.append(email) or True)
    saida = asyncio.run(Etapas(portas).guarda(ContextoFalso(), None))

    assert (saida.barrada, saida.motivo, vistos) == (False, None, ["ana@exemplo.com"])
    assert (len(falsas.pedidos["em_rajada"]), falsas.pedidos["teto_estourou"]) == (1, [])


@precisa_banco
def test_conta_as_conversas_novas_do_contato_nos_eventos(engine):
    ver(engine, 1, 50)
    ver(engine, 2, 40)
    ver(engine, 7, 30, contato=99)

    assert contato_em_rajada(engine, CONFIG, 12, 3)
    assert not contato_em_rajada(engine, FOLGADA, 12, 3)
    assert not contato_em_rajada(engine, CONFIG, 12, 2)

    ver(engine, 3, 10)
    assert contato_em_rajada(engine, CONFIG, 12, 2)
    assert not contato_em_rajada(engine, CONFIG, 12, 1)
    assert not contato_em_rajada(engine, CONFIG, 99, 9)

    ver(engine, 3, 3000)
    assert contato_em_rajada(engine, CONFIG, 12, 4)
    assert not contato_em_rajada(engine, CONFIG, 12, 3)

    ver(engine, 2, 3000)
    assert not contato_em_rajada(engine, CONFIG, 12, 4)
