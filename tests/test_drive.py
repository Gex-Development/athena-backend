import httpx
import pytest

from athena.planilhas import drive as modulo
from athena.planilhas.drive import PDF, PLANILHA, Drive, DriveRecusado
from athena.planilhas.google import ErroGoogle

ID = "1" + "a" * 30
RAIZ = f"/drive/v3/files/{ID}"


class DriveFalso:
    def __init__(self, mime, **dados):
        self.dados = {"id": ID, "name": "Manual", "mimeType": mime} | dados
        self.corpos, self.pedidos = {}, []
        self.http = httpx.Client(transport=httpx.MockTransport(self.responder))

    def responder(self, pedido):
        self.pedidos.append(pedido)
        assert pedido.headers["authorization"] == "Bearer acesso"
        params = pedido.url.params
        assert params["supportsAllDrives"] == "true"
        exportado = params.get("mimeType")
        assert pedido.url.path == (f"{RAIZ}/export" if exportado else RAIZ)
        resposta = self.corpos.get(exportado or params.get("alt", "dados"), (200, None))
        status, corpo = resposta.pop(0) if isinstance(resposta, list) else resposta
        if status == 0:
            raise httpx.ReadTimeout(corpo)
        if status != 200:
            return httpx.Response(status, json={"error": {"errors": [{"reason": corpo}]}})
        return httpx.Response(200, content=corpo) if corpo else httpx.Response(200, json=self.dados)

    def abrir(self, ligadas=()):
        return Drive(self.http, "acesso").abrir(ID, ligadas)


@pytest.mark.parametrize(
    ("mime", "pedido", "tipo", "formato", "informado"),
    [
        (PDF, "media", "pdf", "pdf", ""),
        ("text/html", "media", "texto", "html", "text/html"),
        ("text/csv", "media", "texto", "texto", "text/csv"),
        (modulo.DOCUMENTO, "text/html", "documento", "html", "text/html; charset=utf-8"),
        (modulo.APRESENTACAO, "text/plain", "apresentacao", "texto", "text/plain; charset=utf-8"),
    ],
)
def test_cada_tipo_e_baixado_ou_exportado(mime, pedido, tipo, formato, informado):
    falso = DriveFalso(mime)
    falso.corpos[pedido] = (200, b"corpo")
    nome, lido, baixado, aviso = falso.abrir()
    assert (nome, lido, aviso, baixado.corpo) == ("Manual", tipo, "", b"corpo")
    assert (baixado.tipo, baixado.tipo_informado) == (formato, informado)


def test_documento_grande_vira_so_texto_com_aviso():
    falso = DriveFalso(modulo.DOCUMENTO)
    falso.corpos = {"text/html": (403, "exportSizeLimitExceeded"), "text/plain": (200, b"Oi")}
    aberto = falso.abrir()
    assert (aberto.baixado.corpo, aberto.baixado.tipo) == (b"Oi", "texto")
    assert aberto.aviso == modulo.SO_O_TEXTO


@pytest.mark.parametrize(
    ("mime", "dados", "mensagem"),
    [
        (PDF, {"trashed": True}, "lixeira"),
        (modulo.PASTA, {}, "é uma pasta"),
        (PLANILHA, {}, "não está ligada"),
        ("image/png", {}, r"ainda não lê \(image/png\)"),
        ("", {}, "desconhecido"),
    ],
)
def test_o_que_nao_abre_e_recusado_antes_de_baixar(mime, dados, mensagem):
    falso = DriveFalso(mime, **dados)

    with pytest.raises(DriveRecusado, match=mensagem):
        falso.abrir()
    assert len(falso.pedidos) == 1
    if mime == PLANILHA:
        with pytest.raises(DriveRecusado, match="planilha_ler"):
            falso.abrir({ID: "Manual"})


@pytest.mark.parametrize("motivo", ["grande", "exportSizeLimitExceeded"])
@pytest.mark.parametrize("mime", [PDF, modulo.DOCUMENTO, modulo.APRESENTACAO])
def test_arquivo_grande_demais_e_recusado_com_o_limite(monkeypatch, mime, motivo):
    falso = DriveFalso(mime)
    resposta = (200, b"x" * 50) if motivo == "grande" else (403, motivo)
    falso.corpos = dict.fromkeys(("media", "text/html", "text/plain"), resposta)
    if motivo == "grande":
        for teto in ("MAX_PDF", "MAX_TEXTO", "MAX_EXPORTADO"):
            monkeypatch.setattr(modulo, teto, 10)

    with pytest.raises(DriveRecusado, match="passa do limite"):
        falso.abrir()


def test_permissao_que_falta_nao_e_tentada_de_novo():
    falso = DriveFalso(PDF)
    falso.corpos["media"] = (403, "insufficientPermissions")

    with pytest.raises(ErroGoogle) as falha:
        falso.abrir()

    assert "Falta a permissão" in falha.value.mensagem
    assert len(falso.pedidos) == 2


CERTO = (200, b"%PDF-1.7")


@pytest.mark.parametrize("ruim", [(429, "x"), (503, "x"), (0, "rede")])
@pytest.mark.parametrize("onde", ["dados", "media"])
def test_falha_passageira_e_tentada_so_mais_uma_vez(monkeypatch, onde, ruim):
    monkeypatch.setattr(modulo, "PAUSA", 0)
    falso = DriveFalso(PDF)
    falso.corpos = {"media": CERTO, onde: [ruim, (200, None) if onde == "dados" else CERTO]}
    assert falso.abrir().baixado.corpo == b"%PDF-1.7"

    falso.corpos = {"media": CERTO, onde: [ruim] * 3}
    with pytest.raises(ErroGoogle):
        falso.abrir()
    assert len(falso.corpos[onde]) == 1
