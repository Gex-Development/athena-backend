import pytest

from athena.agentes.carga import original_do_contato
from athena.agentes.duplicado import conversa_original
from athena.ferramentas.chatwoot.avisos import TITULO
from athena.ferramentas.chatwoot.leitura import Pagina
from athena.ferramentas.chatwoot.modelos import Conversa
from athena.ferramentas.chatwoot.rotas import FalhaChatwoot, Prazo
from tests.fluxo_falso import entrada, mensagem
from tests.portas_falsas import PortasFalsas
from tests.test_fluxo import atravessar

LINK = "https://chat.exemplo.com/app/accounts/1/conversations/70"
REGRA = "- o mesmo contato já tem outra conversa aberta ou aberta nas últimas 24 horas\n"
AGORA = 1_796_400_000
HORA = 3600


def conversa(numero, horas=0, status="open", etiquetas=(), contato=12):
    return Conversa.model_validate(
        {
            "id": numero,
            "account_id": 1,
            "inbox_id": 10,
            "status": status,
            "created_at": AGORA - horas * HORA,
            "labels": list(etiquetas),
            "meta": {"sender": {"id": contato}},
        }
    )


class Leitor:
    def __init__(self, *conversas, falha=False):
        self.conversas, self.falha, self.pedidos = conversas, falha, []

    def conversas_do_contato(self, contato_id, prazo):
        self.pedidos.append(contato_id)
        if self.falha:
            raise FalhaChatwoot("indisponivel")
        return Pagina(self.conversas, True)


def test_conversa_duplicada_para_na_guarda_com_etiqueta_e_link_da_original():
    falsas = PortasFalsas(original=(70, LINK))
    resultado, trilha, _ = atravessar(falsas, entrada(original=70))

    assert (resultado, trilha.resumo) == ("barrada", [("guarda", "barrada_flood")])
    dados = trilha[0].completo()
    assert (dados["motivo"], dados["original"]) == ("conversa_duplicada", 70)
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.etiquetas, aviso.atributos, aviso.resolver) == (["duplicado"], {}, True)
    assert (aviso.conversa_id, aviso.mensagem_id) == (77, 900)
    assert aviso.nota_privada.startswith(f"{TITULO}\n\n**🔁 Conversa duplicada**\n{REGRA}")
    assert aviso.nota_privada.endswith(f"\n- **Conversa original:** {LINK}")
    assert falsas.pedidos["classificar"] == []


def test_contato_em_rajada_aparece_como_p0_com_nota_para_uma_pessoa():
    falsas = PortasFalsas(em_rajada=True)
    resultado, trilha, _ = atravessar(falsas)

    assert (resultado, trilha[0].completo()["motivo"]) == ("barrada", "rajada_contato")
    (aviso,) = falsas.pedidos["gravar"]
    assert (aviso.atributos, aviso.etiquetas) == ({"ia_prioridade": "P0"}, [])
    assert "\n\n**🚨 Contato em rajada**\n" in aviso.nota_privada
    assert aviso.resolver is False
    assert falsas.pedidos["classificar"] == []

    seguinte = entrada(recentes=[mensagem("outra frase", minutos=30)])
    assert atravessar(falsas, seguinte)[0] == "barrada"
    assert len(falsas.pedidos["gravar"]) == 1


def test_duplicada_de_contato_em_rajada_resolve_e_sobe_a_original_para_p0():
    falsas = PortasFalsas(em_rajada=True, original=(70, LINK))
    resultado, trilha, _ = atravessar(falsas, entrada(original=70))

    assert (resultado, trilha[0].completo()["motivo"]) == ("barrada", "conversa_duplicada")
    original, aviso = falsas.pedidos["gravar"]
    assert (aviso.etiquetas, aviso.atributos, aviso.resolver) == (["duplicado"], {}, True)
    assert aviso.nota_privada.endswith("- **Prioridade:** P0 na conversa original, para uma pessoa")
    assert (original.conversa_id, original.atributos) == (70, {"ia_prioridade": "P0"})
    assert (original.nota_privada, original.resolver) == (None, False)


def test_teto_estourado_nao_impede_de_barrar_a_duplicada():
    falsas = PortasFalsas(teto_estourou=True, original=(70, LINK))
    resultado, trilha, _ = atravessar(falsas, entrada(original=70))

    assert (resultado, trilha[0].completo()["motivo"]) == ("barrada", "conversa_duplicada")


def test_conversa_sem_original_segue_para_a_classificacao():
    resultado, trilha, falsas = atravessar()

    assert "original" not in trilha[0].completo()
    assert len(falsas.pedidos["original"]) == 1
    assert len(falsas.pedidos["classificar"]) == 1
    assert resultado == "sugerida"


@pytest.mark.parametrize(
    ("outras", "esperada"),
    [
        ([conversa(70, horas=2)], 70),
        ([conversa(70, horas=200)], 70),
        ([conversa(70, horas=23, status="resolved")], 70),
        ([conversa(70, horas=25, status="resolved")], None),
        ([conversa(70, horas=200, status="pending")], 70),
        ([conversa(70, horas=2, etiquetas=["duplicado"])], 70),
        ([conversa(80, horas=-1)], None),
        ([conversa(76)], 76),
        ([conversa(78)], None),
        ([conversa(70, horas=5), conversa(71, horas=9), conversa(72, horas=1)], 71),
        ([conversa(77)], None),
        ([], None),
    ],
)
def test_original_e_a_conversa_mais_antiga_do_contato_aberta_ou_de_24_horas(outras, esperada):
    assert conversa_original(conversa(77), outras) == esperada


def test_texto_diferente_em_cada_conversa_continua_duplicado():
    leitor = Leitor(conversa(70, horas=3), conversa(71, horas=2), conversa(72, horas=1))

    assert original_do_contato(leitor, conversa(73), Prazo()) == 70
    assert leitor.pedidos == [12]


def test_sem_leitura_do_chatwoot_a_conversa_nao_vira_duplicada():
    assert original_do_contato(Leitor(falha=True), conversa(77), Prazo()) is None
