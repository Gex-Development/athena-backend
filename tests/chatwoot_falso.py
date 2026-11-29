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


def mensagem(numero, **campos):
    return {
        "id": numero,
        "conversation_id": 702,
        "inbox_id": 62,
        "content": f"texto {numero}",
        "message_type": 0,
        "private": False,
        "created_at": 1_790_000_000 + numero,
        "sender": {"id": 5, "type": "contact"},
    } | campos


def contato(numero, *caixas, **campos):
    return {
        "id": numero,
        "name": "Ana Inventada",
        "email": CLIENTE,
        "phone_number": "+5511999998888",
        "contact_inboxes": [{"inbox": {"id": caixa}} for caixa in caixas or (62,)],
    } | campos
