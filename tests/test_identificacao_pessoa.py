from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

import pytest

from athena.ia.estruturado import Uso
from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.extracao import Candidatos
from athena.identificacao.identificar import Conversa, Vinculo, identificar
from athena.identificacao.pedidos import Chaves, Indice
from athena.identificacao.pessoa import OutroContato, agrupar_pessoas, chaves_da_pessoa
from athena.identificacao.resolucao import Contato, Dono, pela_pessoa
from athena.sensor.estado import Msg
from tests.lake_falso import T0, LakeFalso, grupo

ANA, BIA, NOVO = "ana@exemplo.com", "bia@exemplo.com", "novo@exemplo.com"
H_ANA, H_BIA, H_NOVO = map(hash_do_email, (ANA, BIA, NOVO))
TELEFONE, OUTRO_TELEFONE = "5551234567", "5557654321"
H_TELEFONE, H_OUTRO_TELEFONE = map(hash_do_telefone, (TELEFONE, OUTRO_TELEFONE))
DA_ANA, DA_BIA = grupo("AAAA1111", ANA), grupo("BBBB2222", BIA)
SMS = Contato(telefone=TELEFONE, id_contato=2)
NAO_CHAMAR = partial(pytest.fail, "não era para chamar o modelo")
NADA = Chaves()


def outro(id_contato=1, dias=3, email=None, telefone=None, clientes=()):
    return OutroContato(id_contato, T0 - timedelta(days=dias), email, telefone, clientes)


def chaves(*outros, contatos=(SMS,)):
    return chaves_da_pessoa(contatos, outros, T0)


def rodar(lake, *outros, texto="quero ajuda", contatos=(SMS,), extrair=NAO_CHAMAR):
    conversa = Conversa([Msg("cliente", "t", texto)], T0, contatos, (), outros)
    return identificar(conversa, lake, lambda _: Vinculo(0.9, 0.5), extrair)


def resumo(resultado):
    return [(p.grupo.id_grupo, p.regra, p.como_achou) for p in resultado.pedidos]


def test_email_telefone_e_cliente_do_lake_ligam_a_mesma_pessoa():
    contatos = [
        (4, None, None),
        (3, None, "t9"),
        (2, "e1", "t9"),
        (1, "e1", None),
        (5, "e5", None),
        (6, "t9", None),
    ]

    assert agrupar_pessoas(contatos, [(4, "e1")]) == {1: 1, 2: 1, 3: 1, 4: 1, 5: 5, 6: 6}
    assert agrupar_pessoas([], [(8, "e1"), (7, "e1")]) == {7: 7, 8: 7}
    assert agrupar_pessoas([]) == {}


def test_ligacao_e_transitiva_e_junta_as_chaves_da_outra_conversa():
    ponte = outro(5, email=H_BIA, telefone=H_TELEFONE)
    distante = outro(6, email=H_BIA, telefone=H_OUTRO_TELEFONE, clientes=(H_ANA,))
    estranho = outro(7, email=H_NOVO)

    achadas = chaves(estranho, distante, ponte)

    telefones = {H_TELEFONE, H_OUTRO_TELEFONE}
    assert achadas == Chaves(clientes={H_ANA, H_BIA}, telefones=telefones)
    assert chaves(estranho, distante) == NADA


def test_contato_fora_da_janela_ainda_liga_mas_nao_empresta_as_chaves():
    ponte = outro(5, 90, H_BIA, H_TELEFONE)

    assert chaves(ponte, outro(6, email=H_BIA, clientes=(H_ANA,))).clientes == {H_ANA, H_BIA}
    assert chaves(ponte) == NADA


@pytest.mark.parametrize(
    ("dias", "entra"), [(30, True), (30.001, False), (-30, True), (-30.001, False)]
)
def test_janela_e_de_30_dias_para_tras_e_para_frente(dias, entra):
    esperado = Chaves(clientes={H_ANA}) if entra else NADA

    assert chaves(outro(2, dias, clientes=(H_ANA,))) == esperado


@pytest.mark.parametrize(("hora", "entra"), [(12, False), (13, True)])
def test_janela_conta_as_horas_de_verdade_na_troca_do_horario_de_verao(hora, entra):
    nova_york = ZoneInfo("America/New_York")
    conversa_em = datetime(2026, 10, 21, hora, tzinfo=nova_york)
    primeira = datetime(2026, 11, 20, 12, tzinfo=nova_york)
    da_ana = OutroContato(2, conversa_em, clientes=(H_ANA,))

    assert (chaves_da_pessoa((SMS,), (da_ana,), primeira) != NADA) is entra


@pytest.mark.parametrize("contato", [Contato(BIA), Contato(None, TELEFONE), Contato(id_contato=9)])
def test_liga_por_email_por_telefone_ou_pelo_mesmo_contato(contato):
    outros = [
        outro(5, email=H_BIA, clientes=(H_ANA,)),
        outro(6, telefone=H_TELEFONE, clientes=(H_ANA,)),
        outro(9, clientes=(H_ANA,)),
    ]
    sem_ligacao = [outro(8, email=H_NOVO, telefone=H_OUTRO_TELEFONE, clientes=(H_NOVO,))]

    achadas = chaves(*outros, *sem_ligacao, contatos=(Contato(), contato))

    assert H_ANA in achadas.clientes
    assert (H_NOVO in achadas.clientes, H_OUTRO_TELEFONE in achadas.telefones) == (False, False)
    assert chaves(*outros, contatos=()) == NADA


def do_indice(clientes_no_telefone=2, **buscadas):
    telefone = {"telefone": TELEFONE, "clientes_no_telefone": clientes_no_telefone}
    indice = Indice([grupo("A1", ANA, **telefone), grupo("B1", BIA, **telefone)])
    return pela_pessoa(Chaves(**buscadas), indice)


def match(*clientes):
    return Dono("match", "outra_conversa", clientes)


AMBIGUO = Dono("ambiguo", "outra_conversa")
DUAS = tuple(sorted((H_ANA, H_BIA)))


@pytest.mark.parametrize(
    ("cadastros", "buscadas", "esperado"),
    [
        (2, {"clientes": {H_ANA, H_NOVO}}, match(H_ANA)),
        (2, {"clientes": {H_ANA, H_BIA}}, AMBIGUO),
        (2, {"clientes": {H_ANA}, "telefones": {H_TELEFONE}}, match(H_ANA, H_BIA)),
        (9, {"clientes": {H_ANA}, "telefones": {H_TELEFONE}}, match(H_ANA)),
        (None, {"clientes": {H_ANA}, "telefones": {H_TELEFONE}}, match(H_ANA)),
        (2, {"telefones": {H_TELEFONE, H_OUTRO_TELEFONE}}, match(*DUAS)),
        (9, {"telefones": {H_TELEFONE}}, AMBIGUO),
        (2, {"clientes": {H_NOVO}}, Dono("sem_chave")),
        (2, {}, Dono("sem_chave")),
    ],
)
def test_a_outra_conversa_segue_a_regra_do_contato(cadastros, buscadas, esperado):
    assert do_indice(cadastros, **buscadas) == esperado


def test_dois_telefones_de_pessoas_diferentes_sao_ambiguos():
    um = grupo("A1", ANA, telefone=TELEFONE)
    outro_cadastro = grupo("B1", BIA, telefone=OUTRO_TELEFONE)
    telefones = Chaves(telefones={H_TELEFONE, H_OUTRO_TELEFONE})

    assert pela_pessoa(telefones, Indice([um])) == match(H_ANA)
    assert pela_pessoa(telefones, Indice([um, outro_cadastro])) == AMBIGUO


def test_telefone_compartilhado_nao_esconde_quem_o_email_acha():
    telefone = {"telefone": OUTRO_TELEFONE, "clientes_no_telefone": 9}
    lake = LakeFalso(grupo("AAAA1111", ANA, **telefone), grupo("BBBB2222", BIA, **telefone))

    resultado = rodar(
        lake, outro(email=H_ANA, telefone=H_OUTRO_TELEFONE), outro(telefone=H_TELEFONE, email=H_ANA)
    )

    assert resumo(resultado) == [("AAAA1111", "unico_do_cliente", "outra_conversa")]


def test_conversa_sem_cliente_usa_a_outra_conversa_em_uma_consulta_sem_modelo():
    lake = LakeFalso(DA_ANA, DA_BIA)

    resultado = rodar(lake, outro(email=H_ANA, telefone=H_TELEFONE))

    assert resumo(resultado) == [("AAAA1111", "unico_do_cliente", "outra_conversa")]
    assert (resultado.consultas, resultado.uso) == (1, None)
    assert lake.pedidos == [Chaves(clientes={H_ANA}, telefones={H_TELEFONE})]


def test_o_contato_vem_antes_da_outra_conversa():
    contato = Contato(BIA, id_contato=2)

    resultado = rodar(LakeFalso(DA_ANA, DA_BIA), outro(2, clientes=(H_ANA,)), contatos=(contato,))

    assert resumo(resultado) == [("BBBB2222", "unico_do_cliente", "contato")]


def test_a_outra_conversa_vem_antes_do_codigo_e_o_citado_de_outro_entra_marcado():
    resultado = rodar(
        LakeFalso(DA_ANA, DA_BIA), outro(2, clientes=(H_ANA,)), texto="my order is BBBB2222"
    )

    perto = ("AAAA1111", "perto_do_citado", "outra_conversa")
    assert resumo(resultado) == [perto, ("BBBB2222", "citado", "codigo")]


def test_pessoa_ambigua_para_sem_olhar_o_codigo_nem_chamar_o_modelo():
    resultado = rodar(
        LakeFalso(DA_ANA, DA_BIA), outro(2, clientes=(H_ANA, H_BIA)), texto="order AAAA1111"
    )

    assert (resultado.status, resultado.pedidos, resultado.clientes) == ("ambiguo", (), ())


def test_sem_cliente_na_outra_conversa_segue_para_o_codigo_e_depois_o_modelo():
    sem_cadastro = outro(2, email=H_NOVO)
    uso = Uso("modelo", 0.01, 10, 5)

    def extrair(_):
        return Candidatos([], [BIA], [], uso)

    lake = LakeFalso(DA_ANA, DA_BIA)
    pelo_texto = rodar(lake, sem_cadastro, texto="order AAAA1111")
    assert resumo(pelo_texto) == [("AAAA1111", "citado", "codigo")]
    pela_ia = rodar(lake, sem_cadastro, extrair=extrair)
    assert resumo(pela_ia) == [("BBBB2222", "unico_do_cliente", "ia")]
    assert pela_ia.uso == uso


@pytest.mark.parametrize(
    "dados",
    [
        {"hash_email": ANA},
        {"hash_email": H_ANA.upper()},
        {"hash_telefone": TELEFONE},
        {"hash_telefone": int(TELEFONE)},
        {"clientes": (ANA,)},
        {"clientes": (None,)},
        {"hash_email": ""},
    ],
)
def test_outro_contato_so_aceita_hash_e_o_erro_nao_mostra_o_valor(dados):
    with pytest.raises(ValueError, match="hash") as erro:
        OutroContato(1, T0, **dados)
    assert not any(valor in str(erro.value) for valor in (ANA, TELEFONE))


@pytest.mark.parametrize("clientes", [H_ANA, [H_ANA], iter((H_ANA,)), None])
def test_clientes_do_outro_contato_vem_em_tupla(clientes):
    with pytest.raises(ValueError, match="tupla") as erro:
        outro(clientes=clientes)
    assert H_ANA not in str(erro.value)


@pytest.mark.parametrize("id_contato", [-1, 0, "987654", True, 2.0, None])
def test_id_do_contato_e_um_inteiro_positivo_e_so_o_da_conversa_pode_faltar(id_contato):
    with pytest.raises(ValueError, match="inteiro positivo") as erro:
        outro(id_contato)
    assert "987654" not in str(erro.value)
    if id_contato is not None:
        with pytest.raises(ValueError, match="inteiro positivo"):
            Contato(id_contato=id_contato)


def test_outro_contato_precisa_de_fuso_e_nada_da_pessoa_aparece_no_repr():
    with pytest.raises(ValueError, match="fuso"):
        OutroContato(1, T0.replace(tzinfo=None))
    contato = replace(outro(987654, email=H_BIA, telefone=H_TELEFONE), clientes=(H_ANA,))
    conversa = Conversa([], T0, (Contato(BIA, TELEFONE, 987654),), (), (contato,))
    visto = repr([contato, conversa, rodar(LakeFalso(DA_ANA), contato)])
    assert not any(x in visto for x in ("987654", H_ANA, H_BIA, H_TELEFONE, BIA, TELEFONE))
