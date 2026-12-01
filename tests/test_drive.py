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
        assert pedido.url.params["supportsAllDrives"] == "true"
        if "fields" in pedido.url.params:
            assert pedido.url.path == RAIZ
            return httpx.Response(200, json=self.dados)
        exportado = pedido.url.params.get("mimeType")
        assert pedido.url.path == (f"{RAIZ}/export" if exportado else RAIZ)
        corpos = self.corpos[exportado or pedido.url.params["alt"]]
        status, corpo = corpos.pop(0) if isinstance(corpos, list) else corpos
        if status != 200:
            return httpx.Response(status, json={"error": {"errors": [{"reason": corpo}]}})
        return httpx.Response(200, content=corpo)

    def abrir(self, ligadas=()):
        return Drive(self.http, "acesso").abrir(ID, ligadas)


def test_pdf_e_texto_sao_baixados_como_estao():
    falso = DriveFalso(PDF)
    falso.corpos["media"] = (200, b"%PDF-1.7")
    arquivo = falso.abrir()
    assert (arquivo.nome, arquivo.tipo, arquivo.aviso) == ("Manual", "pdf", "")
    assert (arquivo.baixado.tipo, arquivo.baixado.corpo) == ("pdf", b"%PDF-1.7")

    for mime, formato in (("text/html", "html"), ("text/csv", "texto")):
        falso = DriveFalso(mime)
        falso.corpos["media"] = (200, b"a,b")
        baixado = falso.abrir().baixado
        assert (baixado.tipo, baixado.tipo_informado) == (formato, mime)


def test_documento_e_apresentacao_sao_exportados():
    documento = DriveFalso(modulo.DOCUMENTO)
    documento.corpos["text/html"] = (200, b"<p>Oi</p>")
    aberto = documento.abrir()
    assert (aberto.tipo, aberto.baixado.tipo) == ("documento", "html")

    slides = DriveFalso(modulo.APRESENTACAO)
    slides.corpos["text/plain"] = (200, b"Oi")
    aberta = slides.abrir()
    assert (aberta.tipo, aberta.baixado.tipo) == ("apresentacao", "texto")


@pytest.mark.parametrize("pelo_google", [True, False])
def test_documento_grande_vira_so_texto_com_aviso(monkeypatch, pelo_google):
    falso = DriveFalso(modulo.DOCUMENTO)
    recusado = (403, "exportSizeLimitExceeded")
    falso.corpos = {
        "text/html": recusado if pelo_google else (200, b"x" * 50),
        "text/plain": (200, b"Oi"),
    }
    if not pelo_google:
        monkeypatch.setattr(modulo, "MAX_EXPORTADO", 10)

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


def test_planilha_ligada_manda_usar_a_ferramenta_dela():
    with pytest.raises(DriveRecusado, match="planilha_ler"):
        DriveFalso(PLANILHA).abrir({ID: "Manual"})


def test_arquivo_grande_e_falha_do_google(monkeypatch):
    falso = DriveFalso(PDF)
    falso.corpos["media"] = (200, b"x" * 50)
    monkeypatch.setattr(modulo, "MAX_PDF", 10)
    with pytest.raises(DriveRecusado, match="passa do limite"):
        falso.abrir()

    monkeypatch.undo()
    falso.corpos["media"] = (403, "insufficientPermissions")
    with pytest.raises(ErroGoogle) as falha:
        falso.abrir()
    assert "Falta a permissão" in falha.value.mensagem


@pytest.mark.parametrize("status", [429, 503])
def test_falha_passageira_do_google_e_tentada_mais_uma_vez(monkeypatch, status):
    monkeypatch.setattr(modulo, "PAUSA", 0)
    falso = DriveFalso(PDF)
    falso.corpos["media"] = [(status, "x"), (200, b"%PDF-1.7")]
    assert falso.abrir().baixado.corpo == b"%PDF-1.7"

    falso.corpos["media"] = [(status, "x"), (status, "x"), (200, b"%PDF-1.7")]
    with pytest.raises(ErroGoogle):
        falso.abrir()
