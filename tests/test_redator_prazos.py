import pytest

from athena.redator.prazos import prazos_sem_fonte

FONTES = "Garantia de **30 dias**, janela de 60 dias, 5 a 10 dias úteis, US$ 45, 6 frascos, 24h"
CLIENTE = "You said 45 days and 3-4 weeks!"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("30 days, 30-day, 30 consecutive\ndays, 60 dias, 24 hours and 24h.", []),
        ("It takes 5 to 10 business days, 10 working days or 5–10 dias úteis.", []),
        ("I did not find the 45 days you mentioned.", []),
        ("Você mencionou 45 dias.", []),
        ("You have 6 bottles for US$ 45 in 2026.", []),
        ("", []),
        ("You have 45 days.", ["45 days"]),
        ("You mentioned it, and you will have 45 days.", ["45 days"]),
        ("I can accept the 45 days you mentioned.", ["45 days"]),
        ("You have 45 (forty-five) days, 45 days, 45 days.", ["45 (forty-five) days", "45 days"]),
        ("You have **4\u200b5**\ndays.", ["45 days"]),
        ("It takes 30 to 45 days.", ["30 to 45 days"]),
        ("You have 45 full days or 45+ days.", ["45 full days", "45+ days"]),
        ("It takes 3-4 weeks.", ["3-4 weeks"]),
        ("30 weeks, 30 meses, 30 anos.", ["30 weeks", "30 meses", "30 anos"]),
        ("30 hours, 30 minutes.", ["30 hours", "30 minutes"]),
        ("It takes 10 days or 30 business days.", ["10 days", "30 business days"]),
        ("São 60 dias úteis.", ["60 dias úteis"]),
        ("30 dias (úteis), 30 dias-úteis.", ["30 dias (úteis", "30 dias-úteis"]),
        ("30 days (business), 30 days - working.", ["30 days (business", "30 days - working"]),
        ("You have 45 full  business days.", ["45 full business days"]),
        ("It takes 45 to \n60 days.", ["45 to 60 days"]),
        ("You mentioned it:\n \n45 days.", ["45 days"]),
        ("You have 30.5 days or 6 months.", ["30.5 days", "6 months"]),
        ("You have forty-five (45) days, the 45th day.", ["45) days", "45th day"]),
        ("45 or more days, 30 more business days.", ["45 or more days", "30 more business days"]),
        ("You mentioned 90 days.", ["90 days"]),
        ("I will, " + "x " * 200 + "you mentioned 45 days.", ["45 days"]),
    ],
)
def test_prazo_so_passa_com_fonte_ou_citando_o_cliente(texto, esperado):
    assert prazos_sem_fonte(texto, FONTES, CLIENTE) == esperado


def test_texto_enorme_nao_trava():
    prazos_sem_fonte("you mentioned 45 days, " * 500, "30 (dias " * 500, "45 days, 1 a " * 500)
