import re

MOTIVO = re.compile(r"[A-Za-z_]{1,60}")
DESCONHECIDO = "error"
RECUSAS_DO_CLIENTE = {"invalid_client", "unauthorized_client", "deleted_client", "disabled_client"}
FALTA_DE_ESCOPO = {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}
RECUSAS = {"invalid_grant", "ilegivel", "desconectada", *RECUSAS_DO_CLIENTE, *FALTA_DE_ESCOPO}
COTA_DO_DIA = "dailyLimitExceeded"
MOTIVOS_DE_COTA = {
    "rateLimitExceeded",
    "userRateLimitExceeded",
    "RATE_LIMIT_EXCEEDED",
    "RESOURCE_EXHAUSTED",
    COTA_DO_DIA,
}
MOTIVOS_DE_API_DESLIGADA = {"accessNotConfigured", "SERVICE_DISABLED"}
ARQUIVO_PERDIDO = {"lixeira", "outro_tipo"}
CLIENTE_RECUSADO = (
    "O Google recusou o Client ID ou o Client Secret (o cliente OAuth foi apagado ou desativado, "
    "ou o segredo foi trocado no Google Cloud). Salve a credencial de novo e reconecte."
)
ESCOPO_INCOMPLETO = (
    "A autorização não inclui as duas permissões de leitura (Planilhas e Drive). Reconecte e "
    "aceite as duas."
)
NAO_NATIVO = (
    "Este arquivo não é uma planilha nativa do Google (é um Excel aberto no Drive?). Converta para "
    "Planilhas Google para a Athena ler."
)
INESPERADA = "O Google deu uma resposta inesperada. Tente de novo em instantes."
SEM_RESPOSTA = "O Google não respondeu. Tente de novo em instantes."
POR_MOTIVO = {
    **dict.fromkeys(RECUSAS_DO_CLIENTE, CLIENTE_RECUSADO),
    **dict.fromkeys(FALTA_DE_ESCOPO, ESCOPO_INCOMPLETO),
    "desconectada": "A integração Planilhas não está conectada agora.",
    "banco": "A autorização guardada não pôde ser lida agora. Tente de novo em instantes.",
    "ilegivel": "A autorização guardada não abre com a chave atual. Reconecte.",
    "invalid_grant": (
        "O Google expirou ou cancelou a autorização. Reconecte. Se isso se repetir a cada 7 dias, "
        "a tela de consentimento do Google Cloud deve estar em modo de teste: deixe-a como Interna "
        "(Google Workspace) ou publique o app."
    ),
    "too_large": (
        "Esta parte da planilha tem texto demais para ser lida de uma vez. Peça ao responsável "
        "para dividir a aba ou encurtar as células muito longas."
    ),
    "lixeira": "A planilha está na lixeira do Drive.",
    "outro_tipo": "O arquivo não é mais uma planilha do Google.",
    "failedPrecondition": NAO_NATIVO,
    "FAILED_PRECONDITION": NAO_NATIVO,
    "network": SEM_RESPOSTA,
    "bad_response": INESPERADA,
    "token_error": INESPERADA,
    COTA_DO_DIA: "A cota diária de leituras do Google acabou. Tente de novo amanhã.",
}
POR_STATUS = {
    0: "A leitura no Google falhou. Tente de novo em instantes.",
    401: "O Google recusou a autorização. Reconecte a integração Planilhas.",
    403: "A conta do Google conectada não tem acesso a este arquivo.",
    404: "Arquivo não encontrado no Google: foi apagado ou a conta conectada perdeu o acesso.",
    408: SEM_RESPOSTA,
}


def motivo_valido(valor: object) -> bool:
    return isinstance(valor, str) and MOTIVO.fullmatch(valor) is not None


class ErroGoogle(Exception):
    def __init__(self, status: int, motivo: str) -> None:
        self.status = status
        self.motivo = motivo if motivo_valido(motivo) else DESCONHECIDO
        super().__init__(status, self.motivo)

    def __str__(self) -> str:
        return f"Google: HTTP {self.status}, {self.motivo}"

    @property
    def cota(self) -> bool:
        return self.status == 429 or self.motivo in MOTIVOS_DE_COTA

    @property
    def api_desligada(self) -> bool:
        return self.status == 403 and self.motivo in MOTIVOS_DE_API_DESLIGADA

    @property
    def sem_acesso(self) -> bool:
        if self.motivo in ARQUIVO_PERDIDO or self.status == 404:
            return True
        outra_causa = self.cota or self.api_desligada or self.sem_autorizacao
        return self.status == 403 and not outra_causa

    @property
    def sem_autorizacao(self) -> bool:
        return self.motivo in RECUSAS or self.status == 401

    @property
    def passageira(self) -> bool:
        if self.motivo == COTA_DO_DIA:
            return False
        return self.motivo == "network" or self.cota or self.status == 408 or self.status >= 500

    @property
    def mensagem(self) -> str:
        if self.motivo in POR_MOTIVO:
            return POR_MOTIVO[self.motivo]
        if self.cota:
            return (
                "O Google limitou as leituras por um instante (cota por minuto). Tente de novo em "
                "um minuto."
            )
        if self.api_desligada:
            return (
                "A API do Google Sheets ou do Google Drive não está ativada no projeto do Google "
                "Cloud. Ative as duas em APIs e serviços e tente de novo."
            )
        if self.status >= 500:
            return "O Google está instável agora. Tente de novo em instantes."
        return POR_STATUS.get(self.status, "O Google recusou a leitura deste arquivo.")
