import pytest

from athena.ia.estruturado import Uso
from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.extracao import Candidatos
from athena.identificacao.pedidos import Indice
from athena.identificacao.resolucao import (
    Contato,
    Dono,
    chaves_dos_candidatos,
    chaves_dos_contatos,
    pelo_codigo,
    pelo_contato,
    pelos_candidatos,
)
from tests.lake_falso import grupo

ANA, BIA, CAU = "ana@exemplo.com", "bia@exemplo.com", "cau@exemplo.com"
H_ANA, H_BIA, H_CAU = map(hash_do_email, (ANA, BIA, CAU))
TELEFONE = "5551234567"
REPETIDO = ("DUP11111",)


def lidos(pedidos=(), emails=(), telefones=()):
    return Candidatos(list(pedidos), list(emails), list(telefones), Uso(None, None, None, None))


def mesmo_telefone(quantos):
    dados = {"telefone": TELEFONE, "clientes_no_telefone": quantos}
    return Indice([grupo("AAAA1111", ANA, **dados), grupo("BBBB2222", BIA, **dados)])


def test_email_e_telefone_viram_hash_e_codigo_vai_normalizado():
    contatos = [Contato(f" {ANA.upper()} ", f"+1 {TELEFONE}"), Contato(), Contato(" ", "abc")]

    chaves = chaves_dos_contatos(contatos, ["#aaaa1111-B01", "", "#"])

    assert chaves == chaves_dos_candidatos(lidos(["AAAA1111"], [ANA], [TELEFONE]))
    assert chaves.clientes == {H_ANA}
    assert chaves.telefones == {hash_do_telefone(TELEFONE)}
    assert chaves.codigos == {"AAAA1111"}


def test_sem_nada_para_buscar_as_chaves_saem_vazias():
    assert chaves_dos_contatos([Contato()], []).vazias()
    assert chaves_dos_candidatos(lidos()).vazias()


def test_contatos_da_conversa_juntam_os_cadastros_sem_repetir():
    indice = Indice([grupo("A1", ANA), grupo("B1", BIA)])
    contatos = [Contato(email) for email in ("x@exemplo.com", BIA, ANA, BIA)]

    assert pelo_contato(contatos, indice) == Dono("match", "contato", (H_BIA, H_ANA))


def test_telefone_confiavel_do_contato_traz_o_outro_cadastro():
    contatos = [Contato(ANA, TELEFONE)]

    assert pelo_contato(contatos, mesmo_telefone(2)).clientes == (H_ANA, H_BIA)
    assert pelo_contato(contatos, mesmo_telefone(9)).clientes == (H_ANA,)


def test_contato_so_com_telefone_de_muita_gente_e_ambiguo():
    so_telefone, desconhecido = Contato(telefone=TELEFONE), Contato("x@exemplo.com")
    indice = mesmo_telefone(9)

    assert pelo_contato([so_telefone, desconhecido], indice) == Dono("ambiguo", "contato")
    assert pelo_contato([so_telefone, Contato(BIA)], indice).clientes == (H_BIA,)


@pytest.mark.parametrize("contatos", [[], [Contato()], [Contato("x@exemplo.com", "abc")]])
def test_contato_que_nao_acha_ninguem_fica_sem_chave(contatos):
    assert pelo_contato(contatos, mesmo_telefone(2)) == Dono("sem_chave")


def test_vale_o_primeiro_codigo_que_existe():
    indice = Indice([grupo("AAAA1111", ANA), grupo("BBBB2222", BIA)])

    dono = pelo_codigo(["", "NADA0000", "#bbbb2222-L02", "AAAA1111"], indice, "codigo")

    assert dono == Dono("match", "codigo", (H_BIA,), "BBBB2222")
    assert pelo_codigo(["", "NADA0000"], indice, "codigo") == Dono("sem_chave")


def test_codigo_de_duas_pessoas_e_ambiguo_e_para_ali():
    indice = Indice([grupo("A1", ANA, codigos=REPETIDO), grupo("B1", BIA, codigos=REPETIDO)])

    assert pelo_codigo(["DUP11111", "A1"], indice, "codigo") == Dono("ambiguo", "codigo")
    assert pelos_candidatos(lidos(["DUP11111"], [ANA]), indice) == Dono("ambiguo", "ia")


def test_codigo_em_dois_pedidos_da_mesma_pessoa_nao_e_ambiguo():
    indice = Indice([grupo("A1", ANA, codigos=REPETIDO), grupo("A2", ANA, codigos=REPETIDO)])

    assert pelo_codigo(REPETIDO, indice, "codigo").clientes == (H_ANA,)


@pytest.mark.parametrize(
    ("candidatos", "esperado"),
    [
        (lidos(["AAAA1111"], [BIA]), Dono("match", "ia", (H_ANA,), "AAAA1111")),
        (lidos(["NADA0000"], [BIA], [TELEFONE]), Dono("match", "ia", (H_BIA,))),
        (lidos((), ["x@exemplo.com"], ["abc", TELEFONE]), Dono("match", "ia", (H_ANA,))),
        (lidos(["NADA0000"], ["x@exemplo.com"], ["5559999999"]), Dono("sem_chave")),
        (lidos(), Dono("sem_chave")),
    ],
)
def test_candidatos_seguem_a_ordem_pedido_email_telefone(candidatos, esperado):
    indice = Indice([grupo("AAAA1111", ANA, telefone=TELEFONE), grupo("BBBB2222", BIA)])

    assert pelos_candidatos(candidatos, indice) == esperado


@pytest.mark.parametrize("quantos", [2, 9])
def test_telefone_extraido_de_mais_de_um_cadastro_e_ambiguo(quantos):
    candidatos = lidos(telefones=[TELEFONE])

    assert pelos_candidatos(candidatos, mesmo_telefone(quantos)) == Dono("ambiguo", "ia")


@pytest.mark.parametrize(
    ("outros", "esperado"),
    [([], ()), ([grupo("B1", ANA, telefone=TELEFONE, codigos=("AAAA1111",))], (H_ANA,))],
)
def test_pedido_sem_cliente_nao_tem_dono_nem_atrapalha_os_outros(outros, esperado):
    sem_dono = grupo("AAAA1111", BIA, telefone=TELEFONE).model_copy(update={"id_cliente": ""})
    indice = Indice([sem_dono, *outros])

    assert pelo_contato([Contato(telefone=TELEFONE)], indice).clientes == esperado
    assert pelo_codigo(["AAAA1111"], indice, "codigo").clientes == esperado
    assert pelos_candidatos(lidos(telefones=[TELEFONE]), indice).clientes == esperado


@pytest.mark.parametrize("email", [None, ANA])
@pytest.mark.parametrize("contagem", [3, None])
def test_pedido_sem_cliente_nao_derruba_o_telefone_de_tres_cadastros(contagem, email):
    tres = [
        grupo(codigo, dono, telefone=TELEFONE, clientes_no_telefone=3)
        for codigo, dono in (("A1", ANA), ("B1", BIA), ("C1", CAU))
    ]
    sem_dono = tres[0].model_copy(
        update={"id_grupo": "S1", "id_cliente": "", "clientes_no_telefone": contagem}
    )

    dono = pelo_contato([Contato(email, TELEFONE)], Indice([*tres, sem_dono]))

    assert (dono.status, dono.como_achou) == ("match", "contato")
    assert sorted(dono.clientes) == sorted([H_ANA, H_BIA, H_CAU])


def test_repr_nao_mostra_email_telefone_codigo_nem_cliente():
    texto = repr([Contato(ANA, TELEFONE), Dono("match", "ia", (H_ANA,), "AAAA1111")])

    assert not any(dado in texto for dado in (ANA, TELEFONE, H_ANA, "AAAA1111"))
