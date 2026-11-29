MAX_SALTOS = 5
MENSAGENS = {
    "dns": "Não encontrei esse endereço (o nome do site não existe ou o DNS não respondeu).",
    "prazo": "O site demorou demais para responder.",
    "inacessivel": "Não consegui falar com o site (conexão recusada, interrompida ou insegura).",
    "certificado": "O certificado de segurança (HTTPS) do site é inválido.",
    "sem_destino": "A página redireciona sem um destino claro.",
    "saltos": f"A página redireciona demais (mais de {MAX_SALTOS} saltos).",
    "compressao": "A página veio numa compressão que a Athena não lê.",
    "tipo": "Tipo de conteúdo não suportado: a Athena lê páginas HTML, texto e PDF.",
}


class BuscaFalhou(Exception):
    def __init__(self, codigo: str, mensagem: str | None = None) -> None:
        super().__init__(mensagem or MENSAGENS[codigo])
        self.codigo = codigo
