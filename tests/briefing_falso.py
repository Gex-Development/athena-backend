from athena.redator.briefing import Briefing


def briefing(**mudancas):
    base = {
        "cliente": "Jose Sample",
        "objetivo": "explicar o prazo",
        "mensagens_do_cliente": "I want my money back, you said 45 days",
        "primeiro_contato": True,
        "assinatura": "Helena Prado",
    }
    return Briefing(**base | mudancas)
