import smtplib
import ssl
from email.message import EmailMessage

from athena.config.settings import Settings

FALHAS_DE_ENVIO = (OSError, smtplib.SMTPException)


def abrir_smtp(settings: Settings) -> smtplib.SMTP:
    if settings.smtp_porta == 465:
        return smtplib.SMTP_SSL(
            settings.smtp_host,
            settings.smtp_porta,
            context=ssl.create_default_context(),
            timeout=20,
        )
    return smtplib.SMTP(settings.smtp_host, settings.smtp_porta, timeout=20)


def entregar(settings: Settings, mensagem: EmailMessage) -> str | None:
    aceita = False
    try:
        with abrir_smtp(settings) as s:
            if not isinstance(s, smtplib.SMTP_SSL):
                s.starttls(context=ssl.create_default_context())
            s.login(settings.smtp_usuario or "", settings.smtp_senha or "")
            s.send_message(mensagem)
            aceita = True
    except FALHAS_DE_ENVIO as falha:
        return None if aceita else type(falha).__name__
    return None
