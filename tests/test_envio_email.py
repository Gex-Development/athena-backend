import logging
import smtplib
from email.message import EmailMessage

import pytest

from athena import correio
from athena.api import magic_link
from athena.config.settings import Settings


class SmtpFalso:
    def __init__(self, host, porta, **_):
        self.passos = [("conectar", host, porta)]
        SmtpFalso.ultimo = self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.passos.append(("fechar",))

    def starttls(self, **_):
        self.passos.append(("starttls",))

    def login(self, usuario, _senha):
        self.passos.append(("login", usuario))

    def send_message(self, mensagem):
        self.passos.append(("enviar", mensagem["To"]))


class SmtpSslFalso(SmtpFalso, smtplib.SMTP_SSL):
    pass


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setattr(correio.smtplib, "SMTP", SmtpFalso)
    monkeypatch.setattr(correio.smtplib, "SMTP_SSL", SmtpSslFalso)


def configuracao(porta: int) -> Settings:
    return Settings(smtp_porta=porta, smtp_usuario="athena@gexcorp.com.br", smtp_senha="x")


def test_porta_587_usa_starttls_antes_do_login(smtp, caplog):
    caplog.set_level(logging.INFO, logger="athena")

    magic_link.enviar_email(configuracao(587), "ana@gexcorp.com.br", "https://link")

    assert [p[0] for p in SmtpFalso.ultimo.passos] == [
        "conectar",
        "starttls",
        "login",
        "enviar",
        "fechar",
    ]
    assert "domínio gexcorp.com.br" in caplog.text
    assert "ana@" not in caplog.text


def test_porta_465_usa_ssl_direto(smtp):
    magic_link.enviar_email(configuracao(465), "ana@gexcorp.com.br", "https://link")

    assert isinstance(SmtpFalso.ultimo, SmtpSslFalso)
    assert "starttls" not in [p[0] for p in SmtpFalso.ultimo.passos]


def test_falha_no_envio_vira_log_sem_derrubar(monkeypatch, caplog):
    def recusar(*_, **__):
        raise TimeoutError("timed out")

    monkeypatch.setattr(correio.smtplib, "SMTP_SSL", recusar)

    magic_link.enviar_email(configuracao(465), "ana@gexcorp.com.br", "https://link")

    assert "Falha ao enviar o link de acesso por mail.gexcorp.com.br:465" in caplog.text
    assert "ana@" not in caplog.text


def test_destinatario_recusado_nao_vaza_o_email(smtp, monkeypatch, caplog):
    def recusar_destinatario(self, mensagem):
        raise smtplib.SMTPRecipientsRefused({mensagem["To"]: (550, b"no such user")})

    monkeypatch.setattr(SmtpFalso, "send_message", recusar_destinatario)

    magic_link.enviar_email(configuracao(587), "ana@gexcorp.com.br", "https://link")

    assert "(SMTPRecipientsRefused)" in caplog.text
    assert "ana@" not in caplog.text


def test_falha_no_starttls_nao_faz_login(smtp, monkeypatch, caplog):
    def falhar(self, **_):
        raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")

    monkeypatch.setattr(SmtpFalso, "starttls", falhar)

    magic_link.enviar_email(configuracao(587), "ana@gexcorp.com.br", "https://link")

    passos = [p[0] for p in SmtpFalso.ultimo.passos]
    assert "login" not in passos
    assert "enviar" not in passos
    assert "(SMTPNotSupportedError)" in caplog.text


@pytest.mark.parametrize(
    ("falha", "devolvido"),
    [
        (None, None),
        (smtplib.SMTPAuthenticationError(535, b"senha-inventada"), "SMTPAuthenticationError"),
        (ConnectionResetError("ana@exemplo.com"), "ConnectionResetError"),
    ],
)
def test_entregar_devolve_so_o_nome_do_erro(smtp, monkeypatch, falha, devolvido):
    def entrar(*_):
        if falha:
            raise falha

    monkeypatch.setattr(SmtpFalso, "login", entrar)

    assert correio.entregar(configuracao(587), EmailMessage()) == devolvido


@pytest.mark.parametrize(
    "queda", [smtplib.SMTPResponseException(421, b"tchau"), ConnectionResetError("x")]
)
def test_erro_so_ao_encerrar_nao_desfaz_a_mensagem_aceita(smtp, monkeypatch, queda):
    def cair(*_):
        raise queda

    monkeypatch.setattr(SmtpFalso, "__exit__", cair)

    assert correio.entregar(configuracao(587), EmailMessage()) is None


def test_nivel_de_log_em_minusculas_ou_invalido_nao_derruba():
    from athena.config.logs import configurar_logs

    configurar_logs("debug")
    assert logging.getLogger("athena").level == logging.DEBUG
    configurar_logs("verboso")
    assert logging.getLogger("athena").level == logging.INFO
