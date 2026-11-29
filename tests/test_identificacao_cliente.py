import pytest

from athena.identificacao.chaves import hash_do_email, hash_do_telefone
from athena.identificacao.cliente import resolver_cliente

EMAIL = "test@example.com"
TELEFONE = "+1 (555) 123-4567"
HASH_EMAIL = "973dfe463ec85785f5f95af5ba3906eedb2d931c24e69824a89ea65dba4e813b"
HASH_TELEFONE = "3c95277da5fd0da6a1a44ee3fdf56d20af6c6d242695a40e18e6e90dc3c5872c"


def test_hash_do_email_ignora_caixa_e_espacos_como_no_lake():
    assert hash_do_email(EMAIL) == hash_do_email("  Test@Example.COM \n") == HASH_EMAIL


@pytest.mark.parametrize("telefone", [TELEFONE, "5551234567", "15551234567"])
def test_hash_do_telefone_usa_dez_digitos_como_no_lake(telefone):
    assert hash_do_telefone(telefone) == HASH_TELEFONE


@pytest.mark.parametrize("vazio", [None, "", "   "])
def test_chave_vazia_nao_vira_hash(vazio):
    assert hash_do_email(vazio) is None
    assert hash_do_telefone(vazio) is None


@pytest.mark.parametrize(
    "telefone",
    [
        "0000000000",
        "+0 (000) 000-0000",
        "abc",
        "123-4567",
        "(11) 98765-4321",
        "(21) 98765-4321",
        "+55 11 98765-4321",
        "+44 20 7946 0958",
    ],
)
def test_telefone_que_nao_e_dos_eua_nao_vira_hash(telefone):
    assert hash_do_telefone(telefone) is None


def resolver(tabela, email=EMAIL, telefone=TELEFONE, confiavel=False):
    chamadas = []

    def buscar(tipo, chave):
        chamadas.append((tipo, chave))
        return tabela.get(tipo, [])

    return resolver_cliente(email, telefone, buscar, lambda _: confiavel), chamadas


def test_busca_sempre_pelo_email_e_pelo_telefone():
    achado, chamadas = resolver({"email": ["c1", "c1"]})

    assert (achado.status, achado.id_cliente, achado.chave) == ("match", "c1", "email")
    assert achado.mesma_pessoa == ()
    assert chamadas == [("email", HASH_EMAIL), ("telefone", HASH_TELEFONE)]


@pytest.mark.parametrize(("confiavel", "outros"), [(True, ("c2",)), (False, ())])
def test_telefone_so_junta_cadastros_quando_e_confiavel(confiavel, outros):
    achado, _ = resolver({"email": ["c1"], "telefone": ["c1", "c2"]}, confiavel=confiavel)

    assert (achado.status, achado.id_cliente, achado.mesma_pessoa) == ("match", "c1", outros)


def test_telefone_sozinho_com_um_cadastro_da_match():
    achado, _ = resolver({"telefone": ["c2"]})

    assert (achado.status, achado.id_cliente, achado.chave) == ("match", "c2", "telefone")


@pytest.mark.parametrize(
    ("confiavel", "status", "cliente"), [(True, "match", "c2"), (False, "ambiguo", None)]
)
def test_telefone_com_varios_cadastros_depende_da_trava(confiavel, status, cliente):
    achado, _ = resolver({"telefone": ["c3", "c2"]}, email=None, confiavel=confiavel)

    assert (achado.status, achado.id_cliente) == (status, cliente)
    assert achado.mesma_pessoa == (("c3",) if confiavel else ())


def test_email_com_dois_clientes_e_ambiguo_e_nao_consulta_o_telefone():
    achado, chamadas = resolver({"email": ["c1", "c2"], "telefone": ["c3"]}, confiavel=True)

    assert (achado.status, achado.id_cliente, achado.chave) == ("ambiguo", None, "email")
    assert len(chamadas) == 1


def test_sem_chave_utilizavel_nao_consulta_nada():
    achado, chamadas = resolver({}, email=None, telefone="0000000000")

    assert (achado.status, achado.tinha_chave, chamadas) == ("sem_chave", False, [])


def test_chave_que_nao_acha_ninguem_fica_sem_match():
    achado, _ = resolver({}, telefone=None)

    assert (achado.status, achado.tinha_chave) == ("sem_chave", True)


def test_repr_do_cliente_achado_nao_mostra_os_cadastros():
    achado, _ = resolver({"email": ["seg1"], "telefone": ["seg1", "seg2"]}, confiavel=True)

    assert achado.mesma_pessoa == ("seg2",)
    assert "seg" not in repr(achado)
