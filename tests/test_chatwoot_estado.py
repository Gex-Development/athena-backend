import os

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError

from athena.ferramentas.chatwoot import estado
from athena.ferramentas.chatwoot.escrita import resumo_da_nota
from athena.ferramentas.chatwoot.estado import (
    Nota,
    UltimaGravacao,
    ler_notas,
    ler_ultima,
    salvar,
    salvar_nota,
    trava_da_conversa,
)
from athena.ferramentas.chatwoot.gravar import chatwoot_gravar
from athena.ferramentas.chatwoot.travas import Alvo
from athena.ferramentas.contratos import EntradaGravacao
from tests.chatwoot_falso import Chatwoot, conversa
from tests.test_chatwoot_escrita import cliente

URL_TESTE = os.environ.get("ATHENA_TEST_DATABASE_URL")
com_banco = pytest.mark.skipif(not URL_TESTE, reason="sem Postgres de teste")
COLUNAS = {
    "chatwoot_gravacoes": ["conversa_id", "atributos", "etiquetas", "times", "alterado_em"],
    "chatwoot_notas": ["conversa_id", "mensagem_id", "nota_sha256", "nota_id", "criada_em"],
}
CELULAS = [(None, [], False), (3, [], True), (3, [3], False), (4, [3], True)]
CELULAS += [(None, [3], True), (None, [None, 3], False)]
DA_ATHENA = [({}, None), ({}, []), ({}, [None, "alto"]), ({"ia_risco": ""}, None)]
DA_ATHENA += [
    ({"ia_risco": "0.4"}, [0.4]),
    ({"ia_risco": 1.0}, [1]),
    ({"ia_risco": " alto "}, [None, "alto"]),
]
DE_HUMANO = [({"ia_risco": valor}, None) for valor in ("alto", 0, False)]
DE_HUMANO += [({"ia_risco": "alto"}, []), ({"ia_risco": "baixo"}, ["alto"]), ({}, ["alto"])]
RUINS = [{"times": [time]} for time in ("PEDIDO-1", "3", True, 0, 10**5000)]
RUINS += [{"atributos": {"PEDIDO-1": [v]}} for v in (1e999, ["PEDIDO-1"], 10**5000)]
RUINS += [{"atributos": {"PEDIDO-1": "PEDIDO-1"}}, {"etiquetas": "PEDIDO-1"}]
LISTAS = ("do_humano", "tentadas")
RUINS += [{nome: ruim} for nome in LISTAS for ruim in ("PEDIDO-1", {"PEDIDO-1": 1}, [1])]
MUDADOS = [(*caso, False) for caso in DA_ATHENA] + [(*caso, True) for caso in DE_HUMANO]


def alvo(atributos=None, etiquetas=(), time=None):
    meta = {"team": {"id": time}} if time else {}
    crua = conversa(702, custom_attributes=atributos or {}, labels=list(etiquetas), meta=meta)
    return Alvo.model_validate(crua)


@pytest.mark.parametrize(("atual", "gravados", "humano"), MUDADOS)
def test_atributo_mudado_ou_apagado_por_humano(atual, gravados, humano):
    ultima = UltimaGravacao(atributos={"ia_risco": gravados} if gravados is not None else {})
    lido = alvo(atual | {"ia_motivo": "fora do pedido"})

    esperado = {"ia_risco"} if humano else set()
    assert estado.atributos_do_humano(["ia_risco"], lido, ultima) == esperado


def test_etiqueta_que_a_athena_pos_e_sumiu_foi_tirada_por_humano():
    lido, ultima = alvo(etiquetas=["sms"]), UltimaGravacao(etiquetas=["sms", "email"])

    assert estado.etiquetas_tiradas(["sms", "email", "ia-sugeriu"], lido, ultima) == {"email"}


@pytest.mark.parametrize("ver", [estado.atributos_do_humano, estado.etiquetas_tiradas])
def test_texto_no_lugar_da_lista_nao_passa_como_nada_mudou(ver):
    lido, ultima = alvo({"sms": "alto"}), UltimaGravacao(etiquetas=["sms"])
    assert ver(["sms"], lido, ultima) == {"sms"}
    with pytest.raises(TypeError, match="lista"):
        ver("sms", lido, ultima)


@pytest.mark.parametrize(("time", "times", "humano"), CELULAS)
def test_celula_mudada_por_humano(time, times, humano):
    assert estado.celula_do_humano(alvo(time=time), UltimaGravacao(times=times)) is humano


@pytest.mark.parametrize("ruim", RUINS)
def test_valor_invalido_nao_entra_e_nao_vaza(ruim, recwarn):
    with pytest.raises(ValidationError) as erro:
        UltimaGravacao(**ruim)
    with pytest.raises(ValidationError) as ao_salvar:
        salvar(None, 702, UltimaGravacao().model_copy(update=ruim))
    for falha in (erro.value, ao_salvar.value):
        assert "PEDIDO-1" not in f"{falha!r} {falha.errors()}"
    assert not recwarn.list


@pytest.mark.parametrize("ruim", [None, True, 1.5, "PEDIDO-1", 0, -1, 2**63])
def test_numero_invalido_nao_chega_ao_banco_nem_ao_erro(ruim):
    nota, guardada = Nota("a" * 64), UltimaGravacao(etiquetas=["PEDIDO-1"])
    chamadas = [
        lambda: ler_ultima(None, ruim),
        lambda: salvar(None, ruim, guardada),
        lambda: ler_notas(None, ruim),
        lambda: salvar_nota(None, ruim, 7, nota),
        lambda: salvar_nota(None, 702, ruim, nota),
        lambda: trava_da_conversa(None, ruim).__enter__(),
    ]
    if ruim is not None:
        chamadas.append(lambda: salvar_nota(None, 702, 7, nota._replace(id=ruim)))
    for chamada in chamadas:
        with pytest.raises(ValueError, match="número") as erro:
            chamada()
        assert "PEDIDO-1" not in repr(erro.value)


def test_campo_lembrado_e_do_humano_com_qualquer_valor():
    nomes = ["celula", "etiqueta:sms", "ia_risco"]
    guardado = {"atributos": {"ia_risco": [1]}, "etiquetas": ["sms", "email"], "times": [3]}
    ultima = UltimaGravacao(**guardado, do_humano=nomes)

    for lido in (alvo({"ia_risco": 1}, ["sms", "email"], 3), alvo(etiquetas=["email"])):
        assert estado.atributos_do_humano(["ia_risco"], lido, ultima) == {"ia_risco"}
        assert estado.etiquetas_tiradas(["sms", "email"], lido, ultima) == {"sms"}
        assert estado.celula_do_humano(lido, ultima) is True


def test_leitura_que_mostra_o_valor_novo_resolve_o_que_estava_em_duvida():
    atributos = {"ia_risco": [1, 2], "ia_motivo": ["a", "b"], "ia_celula": [], "ia_fase": [3, None]}
    duvida = UltimaGravacao(
        atributos=atributos, etiquetas=["vip"], times=[None, 3], tentadas=["sms", "email"]
    )
    lido = alvo({"ia_risco": "2", "ia_motivo": "a"}, ["email"], 3)
    assert estado.com_o_que_chegou(lido, duvida) == UltimaGravacao(
        atributos=atributos | {"ia_risco": [2], "ia_fase": [None]},
        etiquetas=["email", "vip"],
        times=[3],
        tentadas=["sms"],
    )
    assert estado.com_o_que_chegou(alvo({"ia_fase": 3}), duvida).times == [None, 3]


@pytest.fixture
def motor():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL_TESTE)
    command.upgrade(config, "head")
    motor = create_engine(URL_TESTE)
    with motor.begin() as conexao:
        conexao.execute(text("TRUNCATE athena.chatwoot_gravacoes, athena.chatwoot_notas"))
    yield motor
    motor.dispose()


@com_banco
def test_estado_fica_gravado_por_conversa_e_e_trocado_inteiro(motor):
    primeira = UltimaGravacao(
        atributos={"ia_risco": [None, 0.4]},
        etiquetas=["sms"],
        times=[None, 3],
    )
    segunda = UltimaGravacao(
        atributos={"ia_motivo": ["\\u0000 é 😀", 1e15, 1e-7, True]},
        do_humano=["celula", "etiqueta:sms", "ia_motivo"],
        tentadas=["email"],
    )
    with trava_da_conversa(motor, 702) as conexao:
        assert ler_ultima(conexao, 702) == UltimaGravacao()
        salvar(conexao, 702, primeira)
        assert ler_ultima(conexao, 702) == primeira
        salvar(conexao, 702, segunda)

    with motor.connect() as conexao:
        assert ler_ultima(conexao, 702) == segunda
        assert ler_ultima(conexao, 703) == UltimaGravacao()


@com_banco
def test_registro_antigo_e_lido_e_passa_a_lembrar_o_que_e_do_humano(motor):
    inserir = "INSERT INTO athena.chatwoot_gravacoes (conversa_id, atributos, etiquetas, times) "
    antigo = """VALUES (702, '{"ia_motivo": ["rastreio"]}', '["sms"]', '[3]')"""
    campos = {"atributos": {"ia_motivo": ["rastreio"]}, "etiquetas": ["sms"], "times": [3]}
    with motor.begin() as conexao:
        conexao.execute(text(inserir + antigo))
        assert ler_ultima(conexao, 702) == UltimaGravacao(**campos)
        novo = UltimaGravacao(**campos, do_humano=["celula"], tentadas=["email"])
        salvar(conexao, 702, novo)
        assert ler_ultima(conexao, 702) == novo
        colunas = conexao.execute(text("SELECT atributos FROM athena.chatwoot_gravacoes"))
        lido_pelo_codigo_anterior = colunas.scalar_one()
    listas = {"do_humano": ["celula"], "tentadas": ["email"], "lidos": []}
    assert lido_pelo_codigo_anterior == {"ia_motivo": ["rastreio"]} | listas


@com_banco
def test_trocar_o_registro_atualiza_a_data(motor):
    inserir = "INSERT INTO athena.chatwoot_gravacoes (conversa_id, alterado_em) VALUES "
    with motor.begin() as conexao:
        conexao.execute(text(f"{inserir} (702, '2020-01-01')"))
    with motor.begin() as conexao:
        salvar(conexao, 702, UltimaGravacao(times=[3]))
        hora = conexao.execute(text("SELECT alterado_em FROM athena.chatwoot_gravacoes"))
        assert hora.scalar_one().year > 2020


@com_banco
def test_so_uma_gravacao_por_conversa_e_o_salvo_sobrevive_a_uma_falha(motor):
    with pytest.raises(RuntimeError), trava_da_conversa(motor, 702) as conexao:
        salvar(conexao, 702, UltimaGravacao(etiquetas=["sms"]))
        with pytest.raises(estado.GravacaoEmCurso), trava_da_conversa(motor, 702):
            pass
        with trava_da_conversa(motor, 703):
            pass
        raise RuntimeError

    with trava_da_conversa(motor, 702) as conexao:
        assert ler_ultima(conexao, 702).etiquetas == ["sms"]


@com_banco
def test_queda_do_banco_nao_esconde_a_falha_da_gravacao(motor):
    with pytest.raises(RuntimeError), trava_da_conversa(motor, 704) as conexao:
        with pytest.raises(OperationalError):
            conexao.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))
            conexao.execute(text("SELECT 1"))
        raise RuntimeError


@com_banco
def test_tabelas_nao_guardam_texto_da_nota(motor):
    inspetor = inspect(motor)
    for tabela, nomes in COLUNAS.items():
        colunas = inspetor.get_columns(tabela, schema="athena")
        assert [coluna["name"] for coluna in colunas] == nomes


@pytest.mark.parametrize("ruim", ["PEDIDO-1\x00", "\\\x00", "PEDIDO-1\ud800"])
@pytest.mark.parametrize("campo", ["valor", "chave", "etiqueta"])
def test_texto_que_o_banco_nao_guarda_e_recusado_sem_vazar(ruim, campo):
    campos = {
        "valor": {"atributos": {"ia_pedidos": [ruim]}},
        "chave": {"atributos": {ruim: []}},
        "etiqueta": {"etiquetas": [ruim]},
    }
    ultima = UltimaGravacao.model_construct(**campos[campo])
    with pytest.raises(ValueError) as erro:
        salvar(None, 702, ultima)
    assert "PEDIDO-1" not in f"{erro.value!r} {ultima!r}"


@com_banco
def test_uma_nota_por_mensagem_so_com_sha256_e_numero(motor):
    nota, outra = Nota("a" * 64), Nota("b" * 64, 1001)
    with motor.begin() as conexao:
        salvar_nota(conexao, 702, 7, nota)
        salvar_nota(conexao, 702, 8, nota)
        salvar_nota(conexao, 703, 7, nota)
        salvar_nota(conexao, 702, 7, outra)

    with motor.connect() as conexao:
        assert ler_notas(conexao, 702) == {7: outra, 8: nota}
        assert (ler_notas(conexao, 703), ler_notas(conexao, 704)) == ({7: nota}, {})
        with pytest.raises(IntegrityError):
            conexao.execute(text("UPDATE athena.chatwoot_notas SET nota_sha256 = 'oi'"))


@pytest.mark.parametrize("ruim", ["texto da nota", "A" * 64, "a" * 63, "a" * 64 + "\n", None, b"a"])
def test_texto_da_nota_nao_chega_ao_banco_nem_ao_erro(ruim):
    with pytest.raises(ValueError, match="SHA-256") as erro:
        salvar_nota(None, 702, 9, Nota(ruim))
    assert str(ruim).strip() not in repr(erro.value)


@com_banco
def test_gravacao_inteira_no_banco_com_uma_nota_por_mensagem(motor):
    falso = Chatwoot([conversa(702, custom_attributes={}, labels=[])])
    campos = {"atributos": {"ia_motivo": "rastreio"}, "etiquetas": ["sms"], "celula": "sac"}

    def gravar(mensagem, nota):
        dados = campos | {"conversa_id": 702, "mensagem_id": mensagem, "nota_privada": nota}
        return chatwoot_gravar(EntradaGravacao(**dados), cliente(falso), motor)

    with trava_da_conversa(motor, 702), pytest.raises(estado.GravacaoEmCurso):
        gravar(7, "A")
    assert gravar(7, "A").gravados == ["ia_motivo", "etiqueta:sms", "celula", "nota_privada"]
    falso.conversas[702]["custom_attributes"] = {"ia_motivo": "garantia"}
    assert gravar(7, "B").preservados_do_humano == ["ia_motivo"]
    falso.conversas[702]["custom_attributes"] = {}
    assert gravar(8, "A").preservados_do_humano == ["ia_motivo"]

    nota = "A\n\n**📋 Classificação**\n- **Time:** atribuído pela Athena"
    assert [m["content"] for m in falso.mensagens[702]] == [nota, nota]
    with motor.connect() as conexao:
        guardadas = ler_notas(conexao, 702)
    assert guardadas == {n: (resumo_da_nota(nota), 994 + n) for n in (7, 8)}


@com_banco
def test_leitura_gravada_e_relida_por_conversa(motor):
    falso = Chatwoot([conversa(702, custom_attributes={}, labels=[])])

    def gravar(leitura):
        entrada = EntradaGravacao(conversa_id=702, leitura=leitura)
        return chatwoot_gravar(entrada, cliente(falso), motor)

    assert estado.ler_lidos(motor, 702) == {}
    gravar({"ia_motivo": "rastreio", "ia_submotivo": None, "ia_risco": 1.0})
    assert gravar({"ia_motivo": " garantia ", "ia_prioridade": "P2"}).gravados == []

    lidos = {"ia_motivo": "garantia", "ia_submotivo": "", "ia_risco": "1", "ia_prioridade": "P2"}
    assert (estado.ler_lidos(motor, 702), estado.ler_lidos(motor, 703)) == (lidos, {})
