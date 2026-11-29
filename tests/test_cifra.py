import base64

import pytest

from athena.config.cifra import ChaveInvalida, SegredoCifrado, SegredoIlegivel, cifrar, decifrar

CHAVE = base64.b64encode(b"k" * 32).decode()
OUTRA = base64.b64encode(b"z" * 32).decode()
CURTA = base64.b64encode(b"k" * 16).decode()
SEGREDO = "segredo-inventado-ção"


def trocar_byte(texto):
    bruto = bytearray(base64.b64decode(texto))
    bruto[0] ^= 1
    return base64.b64encode(bruto).decode()


def test_cifra_e_decifra_com_o_mesmo_contexto():
    segredo = cifrar(CHAVE, "a", SEGREDO)

    lido = SegredoCifrado.model_validate_json(segredo.model_dump_json())
    assert decifrar(CHAVE, "a", lido) == SEGREDO
    assert b"segredo-inventado" not in base64.b64decode(segredo.dados)
    assert repr(segredo) == "SegredoCifrado(versao=1)"


def test_cada_segredo_tem_nonce_proprio():
    segredos = [cifrar(CHAVE, "a", SEGREDO) for _ in range(20)]

    assert len({s.nonce for s in segredos}) == len({s.dados for s in segredos}) == 20


@pytest.mark.parametrize(
    ("chave", "contexto", "troca"),
    [
        (OUTRA, "a", {}),
        (CHAVE, "b", {}),
        (CHAVE, "a", {"dados": trocar_byte}),
        (CHAVE, "a", {"nonce": trocar_byte}),
        (CHAVE, "a", {"dados": lambda _: "não é base64"}),
        (CHAVE, "a", {"dados": lambda _: ""}),
        (CHAVE, "a", {"nonce": lambda _: ""}),
    ],
)
def test_chave_contexto_ou_byte_trocado_nao_abre(chave, contexto, troca):
    segredo = cifrar(CHAVE, "a", SEGREDO)
    mexido = segredo.model_copy(update={c: f(getattr(segredo, c)) for c, f in troca.items()})

    with pytest.raises(SegredoIlegivel, match="^segredo ilegível com a chave atual$") as falha:
        decifrar(chave, contexto, mexido)

    assert falha.value.__suppress_context__ and falha.value.__cause__ is None


@pytest.mark.parametrize("chave", [None, "", "não é base64", CURTA, CHAVE + "!"])
def test_chave_que_nao_tem_32_bytes_nao_cifra_nem_decifra(chave):
    segredo = cifrar(CHAVE, "a", SEGREDO)

    for usar in (lambda: cifrar(chave, "a", SEGREDO), lambda: decifrar(chave, "a", segredo)):
        with pytest.raises(SegredoIlegivel, match="^ATHENA_INTEGRATIONS_KEY ausente ou") as falha:
            usar()
        assert falha.type is ChaveInvalida


def test_texto_que_nao_vira_utf8_nao_vai_junto_no_erro():
    with pytest.raises(ValueError, match="^o segredo não é um texto válido$") as falha:
        cifrar(CHAVE, "a", SEGREDO + "\udcff")

    assert falha.value.__suppress_context__ and falha.value.__cause__ is None
