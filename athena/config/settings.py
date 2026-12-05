import base64
import re
from decimal import Decimal
from functools import cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROTAS_PUBLICAS_AGENTOS = ["/", "/health", "/info", "/v1/*"]
CONTA_PROIBIDA_NO_CHATWOOT = 2
REMETENTE = r"(?:[^@\s]+@)?[a-z0-9-]+(?:\.[a-z0-9-]+)+"
MENOR_TOKEN_INTERNO = 32
ETIQUETAS_48H = frozenset(
    {"time-48h", "time-48h-sodaslim", "time-48h-sodatide", "time-48h-gumitide"}
)
OBRIGATORIAS_COMUNS = (
    "chatwoot_api_url",
    "chatwoot_conta",
    "openrouter_api_key",
    "integrations_key",
    "planilhas_client_id",
    "planilhas_client_secret",
)
OBRIGATORIAS_PRODUCAO = {
    "api": (
        "url_publica",
        "origens_permitidas",
        "admins",
        "jwt_chave_publica",
        "jwt_chave_privada",
        "google_client_id",
        "google_client_secret",
        "smtp_usuario",
        "smtp_senha",
        *OBRIGATORIAS_COMUNS,
    ),
    "worker": OBRIGATORIAS_COMUNS,
}


def numeros(texto: str) -> frozenset[int]:
    partes = [parte.strip() for parte in texto.split(",") if parte.strip()]
    if not all(re.fullmatch(r"[1-9][0-9]{0,8}", parte) for parte in partes):
        raise ValueError("só aceita números inteiros positivos de até 9 dígitos e vírgulas")
    return frozenset(map(int, partes))


def times(texto: str) -> dict[str, int]:
    pares = [par.strip() for par in texto.split(",") if par.strip()]
    achados = [re.fullmatch(r"(sac|retencao|bko)=([1-9][0-9]{0,8})", par) for par in pares]
    por_celula = {achado[1]: int(achado[2]) for achado in achados if achado}
    if len(por_celula) < len(pares):
        raise ValueError("ATHENA_CHATWOOT_TIMES aceita sac=N,retencao=N,bko=N, cada um uma vez")
    return por_celula


def remetentes(texto: str) -> frozenset[str]:
    partes = {parte.strip().lower().removeprefix("@") for parte in texto.split(",")} - {""}
    if not all(re.fullmatch(REMETENTE, parte) for parte in partes):
        raise ValueError("ATHENA_REMETENTES_DE_SISTEMA aceita e-mails ou domínios com ponto")
    return frozenset(partes)


Segredo = Annotated[str | None, Field(repr=False)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ATHENA_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )

    papel: Literal["api", "worker"] = "api"
    ambiente: str = "local"
    log_level: str = "INFO"
    database_url: Annotated[str, Field(repr=False)]
    jwt_chave_publica: str | None = None
    jwt_chave_privada: Segredo = None
    google_client_id: str | None = None
    google_client_secret: Segredo = None
    url_publica: str = "http://localhost:5173"
    origens_permitidas: str = ""
    dominios_permitidos: str = "gexcorp.com.br,institutoexperience.com.br"
    admins: str = ""
    alerta_emails: str = ""
    sessao_dias: int = 30
    eventos_retencao_dias: int = Field(default=180, ge=30, le=3650)
    teto_contato_usd: Decimal = Field(default=Decimal("0.50"), gt=0)
    rajada_conversas_hora: int = Field(default=5, ge=2)
    rajada_conversas_dia: int = Field(default=10, ge=2)
    remetentes_de_sistema: str = (
        "logicallcs.io,noreply@clickbank.com,support@buygoods.com,support@cartpanda.com"
    )
    ler_ameaca_disputa: bool = True
    smtp_host: str = "mail.gexcorp.com.br"
    smtp_porta: int = 465
    smtp_usuario: str | None = None
    smtp_senha: Segredo = None
    magic_link_minutos: int = 15
    magic_link_limite: int = 3
    chatwoot_api_url: str | None = None
    chatwoot_conta: int | None = None
    chatwoot_api_token: Segredo = None
    chatwoot_webhook_secret: Segredo = None
    webhook_token_interno: Segredo = None
    debounce_segundos: int = Field(default=10, ge=0, le=60)
    chatwoot_caixas: str = ""
    chatwoot_caixas_atendimento: str = ""
    chatwoot_caixas_sms: str = ""
    chatwoot_escrita: bool = False
    chatwoot_resolver_duplicado: bool = False
    chatwoot_times: str = ""
    chatwoot_etiquetas_48h: str = ""
    openrouter_api_key: Segredo = None
    integrations_key: Segredo = None
    planilhas_client_id: str | None = None
    planilhas_client_secret: Segredo = None
    workgroup: str | None = None
    output: str | None = None
    lake_teto_bytes: int = Field(default=5 * 1024**3, ge=10_000_000)
    aws_region: str = Field(default="us-east-1", validation_alias="AWS_REGION")
    aws_access_key_id: Segredo = Field(default=None, validation_alias="AWS_ACCESS_KEY_ID")
    aws_secret_access_key: Segredo = Field(default=None, validation_alias="AWS_SECRET_ACCESS_KEY")
    aws_profile: str | None = Field(default=None, validation_alias="AWS_PROFILE")

    @classmethod
    def nome_da_variavel(cls, campo: str) -> str:
        alias = cls.model_fields[campo].validation_alias
        return alias if isinstance(alias, str) else f"ATHENA_{campo.upper()}"

    @field_validator("jwt_chave_publica", "jwt_chave_privada")
    @classmethod
    def restaurar_quebras_de_linha(cls, valor: str | None) -> str | None:
        return valor.replace("\\n", "\n") if valor else valor

    @field_validator("integrations_key")
    @classmethod
    def exigir_chave_de_32_bytes(cls, valor: str | None) -> str | None:
        if valor is None:
            return valor
        texto = valor.strip().rstrip("=").replace("-", "+").replace("_", "/")
        try:
            chave = base64.b64decode(texto + "=" * (-len(texto) % 4), validate=True)
        except ValueError:
            chave = b""
        if len(chave) != 32:
            raise ValueError("ATHENA_INTEGRATIONS_KEY precisa ter 32 bytes em base64")
        return base64.b64encode(chave).decode()

    @field_validator("webhook_token_interno")
    @classmethod
    def exigir_token_longo(cls, valor: str | None) -> str | None:
        if valor and len(valor.strip()) < MENOR_TOKEN_INTERNO:
            raise ValueError(
                f"ATHENA_WEBHOOK_TOKEN_INTERNO precisa de {MENOR_TOKEN_INTERNO} caracteres ou mais"
            )
        return valor

    @field_validator("chatwoot_conta")
    @classmethod
    def recusar_conta_proibida(cls, valor: int | None) -> int | None:
        if valor == CONTA_PROIBIDA_NO_CHATWOOT:
            raise ValueError("ATHENA_CHATWOOT_CONTA aponta para uma conta proibida")
        return valor

    @field_validator("chatwoot_caixas", "chatwoot_caixas_atendimento", "chatwoot_caixas_sms")
    @classmethod
    def recusar_lista_invalida(cls, valor: str) -> str:
        numeros(valor)
        return valor

    @field_validator("remetentes_de_sistema")
    @classmethod
    def recusar_remetente_invalido(cls, valor: str) -> str:
        return valor if remetentes(valor) else cls.model_fields["remetentes_de_sistema"].default

    @property
    def times_do_chatwoot(self) -> dict[str, int]:
        return times(self.chatwoot_times)

    @property
    def etiquetas_48h(self) -> frozenset[str]:
        extras = (e.strip() for e in self.chatwoot_etiquetas_48h.split(","))
        return ETIQUETAS_48H | {e for e in extras if e}

    @property
    def sistemas(self) -> frozenset[str]:
        return remetentes(self.remetentes_de_sistema)

    @property
    def caixas_de_leitura(self) -> frozenset[int]:
        return numeros(self.chatwoot_caixas)

    @property
    def caixas_de_atendimento(self) -> frozenset[int]:
        return numeros(self.chatwoot_caixas_atendimento)

    @property
    def caixas_de_sms(self) -> frozenset[int]:
        return numeros(self.chatwoot_caixas_sms)

    @model_validator(mode="after")
    def conferir_caixas(self) -> Settings:
        times(self.chatwoot_times)
        if not self.caixas_de_atendimento <= self.caixas_de_leitura:
            raise ValueError(
                "ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO só aceita caixas de ATHENA_CHATWOOT_CAIXAS"
            )
        return self

    @property
    def planilhas_configuradas(self) -> bool:
        cliente = self.planilhas_client_id and self.planilhas_client_secret
        return bool(cliente and self.integrations_key)

    @property
    def dominios(self) -> set[str]:
        return {d.strip().lower() for d in self.dominios_permitidos.split(",") if d.strip()}

    @property
    def emails_admin(self) -> set[str]:
        return {e.strip().lower() for e in self.admins.split(",") if e.strip()}

    @property
    def emails_alerta(self) -> set[str]:
        proprios = {e.strip().lower() for e in self.alerta_emails.split(",") if e.strip()}
        return proprios or self.emails_admin

    @property
    def origens(self) -> list[str]:
        origens = [o.strip().rstrip("/") for o in self.origens_permitidas.split(",")]
        return [o for o in origens if o] or [self.url_publica.rstrip("/")]

    @field_validator("database_url")
    @classmethod
    def usar_driver_psycopg(cls, valor: str) -> str:
        for prefixo in ("postgres://", "postgresql://"):
            if valor.startswith(prefixo):
                return "postgresql+psycopg://" + valor.removeprefix(prefixo)
        return valor

    @property
    def producao(self) -> bool:
        return self.ambiente != "local"

    @model_validator(mode="after")
    def conferir_fora_do_local(self) -> Settings:
        if not self.producao:
            return self
        if self.aws_profile:
            raise ValueError("AWS_PROFILE não é aceito fora do ambiente local")
        faltando = [
            self.nome_da_variavel(campo)
            for campo in OBRIGATORIAS_PRODUCAO[self.papel]
            if campo not in self.model_fields_set or not str(getattr(self, campo) or "").strip(", ")
        ]
        if faltando:
            raise ValueError(
                f"Obrigatórias fora do ambiente local com ATHENA_PAPEL={self.papel}: "
                f"{', '.join(faltando)}"
            )
        return self


@cache
def get_settings() -> Settings:
    return Settings()
