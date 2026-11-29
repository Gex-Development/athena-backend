CLIENTE = "ana.inventada@exemplo.com"


def conversa(numero, **campos):
    contato = {"id": 5, "name": "Ana Inventada", "email": CLIENTE, "phone_number": "+5511999998888"}
    return {
        "id": numero,
        "account_id": 1,
        "inbox_id": 62,
        "status": "open",
        "created_at": 1_790_000_000,
        "last_activity_at": 1_790_000_000 + numero,
        "meta": {"channel": "Channel::Api", "sender": contato},
    } | campos
