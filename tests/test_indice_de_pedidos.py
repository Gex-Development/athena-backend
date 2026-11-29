import pytest
from pydantic import ValidationError

from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.janela import Compra
from athena.identificacao.pedidos import Chaves, Estorno, Grupo, Indice, Item
from tests.lake_falso import T0, LakeFalso, grupo

ANA, BIA = "ana@exemplo.com", "bia@exemplo.com"
H_ANA, H_BIA = hash_do_email(ANA), hash_do_email(BIA)
TELEFONE = "5551234567"


def test_indice_acha_por_email_telefone_e_codigo_com_sufixo():
    indice = Indice([grupo("AAAA1111", ANA, telefone=TELEFONE, codigos=("AAAA1111", "BBBB2222"))])

    assert indice.buscar("email", H_ANA) == [H_ANA]
    assert indice.buscar("telefone", hash_do_telefone(TELEFONE)) == [H_ANA]
    assert [g.id_grupo for g in indice.do_codigo(" bbbb2222-B01 ")] == ["AAAA1111"]
    assert indice.buscar("email", H_BIA) == []
    assert indice.do_codigo("CCCC3333") == []


@pytest.mark.parametrize(("quantos", "esperado"), [(1, True), (3, True), (4, False), (None, False)])
def test_telefone_com_muitos_cadastros_nao_e_confiavel(quantos, esperado):
    indice = Indice([grupo("A1", ANA, telefone=TELEFONE, clientes_no_telefone=quantos)])

    assert indice.telefone_confiavel(hash_do_telefone(TELEFONE)) is esperado


def test_telefone_com_contagem_desconhecida_ou_com_muitos_donos_nao_e_confiavel():
    sem_contagem = grupo("A1", ANA, telefone=TELEFONE, clientes_no_telefone=None)
    varios = [grupo(f"G{n}", f"{n}@exemplo.com", telefone=TELEFONE) for n in range(4)]

    for grupos in ([sem_contagem, grupo("B1", BIA, telefone=TELEFONE)], varios):
        assert Indice(grupos).telefone_confiavel(hash_do_telefone(TELEFONE)) is False


def test_busca_mais_magra_nao_apaga_o_que_ja_se_sabia():
    cheio = grupo("A1", ANA, telefone=TELEFONE, codigos=("A1", "B2"))
    magro = cheio.model_copy(update={"telefone": None, "codigos": (), "produto": "produto-y"})

    [achado] = Indice([cheio, magro]).grupos.values()

    assert (achado.telefone, achado.codigos) == (cheio.telefone, ("A1", "B2"))
    assert achado.produto == "produto-y"


def test_codigo_com_enfeite_acha_na_fonte_e_no_texto():
    lake = LakeFalso(grupo("AB12CD34", ANA))
    chaves = Chaves(codigos={" ab12cd34-B01 ", "#", ""})

    assert chaves.codigos == {"AB12CD34"}
    assert len(lake.buscar(chaves)) == 1
    assert Indice().citados_no_texto(["pedido ab12 cd34"], lake.grupos) == ["AB12CD34"]
    assert Indice().citados_no_texto(["ab12", "cd34"], lake.grupos) == []


def test_grupo_novo_substitui_o_antigo_e_compras_saem_em_ordem():
    indice = Indice([grupo("A1", ANA, 10), grupo("A2", ANA, 20)])

    indice.juntar([grupo("A1", ANA, 30)])

    assert [g.id_grupo for g in indice.do_cliente(H_ANA)] == ["A1", "A2"]


def test_data_sem_fuso_e_recusada():
    with pytest.raises(ValidationError):
        Grupo(gateway="x", id_grupo="1", id_cliente="c", comprado_em="2026-10-01T10:00:00")


def test_codigo_curto_nao_e_procurado_dentro_do_texto():
    indice = Indice()
    grupos = [grupo("ML3", ANA), grupo("AAAA1111", ANA)]

    assert indice.citados_no_texto(["ml3 e aaaa1111, xaaaa11112"], grupos) == ["AAAA1111"]


SEGREDO = "SEGREDO1"
COM_SEGREDO = [
    (Chaves, {"clientes": {SEGREDO}, "telefones": {SEGREDO}, "codigos": {SEGREDO}}),
    (Item, {"codigo": SEGREDO, "comprado_em": T0, "cobrado_usd": "1"}),
    (Estorno, {"codigo": SEGREDO, "valor_usd": "1"}),
    (
        Grupo,
        {"gateway": "x", "comprado_em": T0, "codigos": (SEGREDO,)}
        | dict.fromkeys(("id_grupo", "id_cliente", "telefone"), SEGREDO),
    ),
]


@pytest.mark.parametrize(("modelo", "dados"), COM_SEGREDO)
def test_codigo_e_chave_nao_aparecem_em_repr_nem_em_erro(modelo, dados):
    assert SEGREDO not in repr(modelo(**dados))
    for ruim in (dict.fromkeys(dados, {"x": SEGREDO}), {"codigos": SEGREDO, "codigo": SEGREDO}):
        with pytest.raises(ValidationError) as falha:
            modelo(**ruim)
        assert SEGREDO not in str(falha.value) + repr(falha.value)


def test_compra_nao_mostra_o_codigo():
    assert SEGREDO not in repr(Compra("x", SEGREDO, T0, (SEGREDO,)))
