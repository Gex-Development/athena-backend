import copy

import pytest

from athena.planilhas.falhas import ErroGoogle


@pytest.mark.parametrize(
    ("status", "motivo", "trecho"),
    [
        (403, "accessNotConfigured", "não está ativada"),
        (403, "SERVICE_DISABLED", "não está ativada"),
        (403, "rateLimitExceeded", "cota por minuto"),
        (403, "RATE_LIMIT_EXCEEDED", "cota por minuto"),
        (403, "RESOURCE_EXHAUSTED", "cota por minuto"),
        (429, "error", "cota por minuto"),
        (403, "dailyLimitExceeded", "cota diária"),
        (403, "insufficientPermissions", "duas permissões"),
        (403, "ACCESS_TOKEN_SCOPE_INSUFFICIENT", "duas permissões"),
        (403, "forbidden", "não tem acesso"),
        (404, "notFound", "não encontrado"),
        (400, "failedPrecondition", "planilha nativa"),
        (400, "FAILED_PRECONDITION", "planilha nativa"),
        (400, "INVALID_ARGUMENT", "recusou a leitura"),
        (400, "SERVICE_DISABLED", "recusou a leitura"),
        (400, "invalid_grant", "7 dias"),
        (401, "invalid_client", "Client ID"),
        (401, "deleted_client", "Client ID"),
        (401, "disabled_client", "Client ID"),
        (401, "error", "Reconecte a integração"),
        (0, "network", "não respondeu"),
        (408, "error", "não respondeu"),
        (0, "bad_response", "resposta inesperada"),
        (0, "token_error", "resposta inesperada"),
        (0, "outro_motivo", "leitura no Google falhou"),
        (0, "too_large", "texto demais"),
        (0, "lixeira", "lixeira"),
        (0, "outro_tipo", "não é mais uma planilha"),
        (0, "desconectada", "não está conectada"),
        (0, "ilegivel", "chave atual"),
        (0, "banco", "não pôde ser lida"),
        (500, "error", "instável"),
        (502, "error", "instável"),
    ],
)
def test_cada_falha_tem_mensagem_pronta_e_sem_detalhe_tecnico(status, motivo, trecho):
    falha = ErroGoogle(status, motivo)

    assert trecho in falha.mensagem
    assert motivo not in falha.mensagem or motivo == "lixeira"


@pytest.mark.parametrize(
    "motivo", ["ana@exemplo.com", "dois termos", "código", "ya29.x", "a\n", "a" * 61, "", None, 7]
)
def test_motivo_que_nao_e_codigo_curto_some_do_erro(motivo):
    falha = ErroGoogle(400, motivo)

    assert falha.motivo == "error"
    assert str(falha) == "Google: HTTP 400, error"
    assert repr(falha) == "ErroGoogle(400, 'error')"


@pytest.mark.parametrize("motivo", ["a" * 60, "_", "Z"])
def test_motivo_curto_e_valido_fica_no_erro(motivo):
    assert ErroGoogle(400, motivo).motivo == motivo


def test_falha_pode_ser_copiada():
    copia = copy.copy(ErroGoogle(403, "forbidden"))

    assert (copia.status, copia.motivo) == (403, "forbidden")


def verdadeiras(propriedade, casos):
    return [caso for caso in casos if getattr(ErroGoogle(*caso), propriedade)]


def test_so_403_com_motivo_proprio_conta_como_api_desligada():
    desligadas = [(403, "accessNotConfigured"), (403, "SERVICE_DISABLED")]
    outras = [(400, "SERVICE_DISABLED"), (403, "forbidden")]

    assert verdadeiras("api_desligada", desligadas + outras) == desligadas


def test_so_perda_de_acesso_conta_como_sem_acesso():
    perdidas = [(404, "notFound"), (403, "forbidden"), (0, "lixeira"), (0, "outro_tipo")]
    outras = [(403, "SERVICE_DISABLED"), (403, "rateLimitExceeded"), (403, "dailyLimitExceeded")]
    outras += [(403, "insufficientPermissions"), (0, "network"), (500, "x"), (401, "error")]
    outras += [(403, "RATE_LIMIT_EXCEEDED"), (403, "RESOURCE_EXHAUSTED")]

    assert verdadeiras("sem_acesso", perdidas + outras) == perdidas


def test_so_recusa_definitiva_conta_como_sem_autorizacao():
    recusas = [(400, "invalid_grant"), (401, "error"), (0, "ilegivel"), (0, "desconectada")]
    recusas += [(403, "insufficientPermissions"), (400, "unauthorized_client")]
    outras = [(0, "banco"), (0, "network"), (403, "forbidden"), (503, "error")]

    assert verdadeiras("sem_autorizacao", recusas + outras) == recusas


def test_so_falha_que_pode_sumir_sozinha_conta_como_passageira():
    curtas = [(0, "network"), (408, "error"), (429, "error"), (403, "userRateLimitExceeded")]
    curtas += [(500, "error"), (503, "UNAVAILABLE")]
    curtas += [(403, "RATE_LIMIT_EXCEEDED"), (403, "RESOURCE_EXHAUSTED")]
    outras = [(403, "dailyLimitExceeded"), (429, "dailyLimitExceeded"), (403, "forbidden")]
    outras += [(0, "too_large"), (0, "bad_response"), (404, "notFound"), (401, "error")]

    assert verdadeiras("passageira", curtas + outras) == curtas
