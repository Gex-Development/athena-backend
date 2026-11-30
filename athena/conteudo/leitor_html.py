import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from athena.conteudo.links import Link, url_absoluta
from athena.conteudo.pagina import MAX_LINKS, MAX_TEXTO, Pagina, limpar

Atributos = dict[str, str]

MAX_ROTULO = 160
POUCO_TEXTO = 250
MUITOS_SCRIPTS = 3
BLOCO = re.compile(
    "p|div|section|article|header|footer|main|aside|nav|ul|ol|li|table|thead|tbody|tfoot|tr|"
    "caption|h[1-6]|br|hr|blockquote|pre|form|figure|figcaption|details|summary|dl|dt|dd|address|"
    "fieldset|option|center|body|html"
)
PULADO = re.compile("script|style|noscript|textarea|svg|template|title")
CASCA = re.compile(r"root|app|__next|__nuxt|svelte|q-app", re.IGNORECASE)
REDIRECIONA = re.compile(r"[\d.]* ?[;,] ?(?:url ?= ?)?['\"]?([^'\"]+)['\"]?", re.IGNORECASE)


@dataclass
class Captura:
    destino: str = ""
    rotulo: str = ""
    alternativo: str = ""
    partes: list[str] = field(default_factory=list)

    def texto(self) -> str:
        textos = map(limpar, ("".join(self.partes), self.alternativo, self.rotulo))
        return next(filter(None, textos), "")


def primeiro(atributos: Atributos, *nomes: str) -> str:
    return next(filter(None, map(atributos.get, nomes)), "")


class LeitorHTML(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__()
        self.pagina = Pagina()
        self.base = base
        self.titulo_social = ""
        self.pulado = ""
        self.partes_puladas: list[str] = []
        self.partes: list[str] = []
        self.prefixo = ""
        self.tamanho = 0
        self.vistos: dict[str, tuple[Link, list[str]]] = {}
        self.ancora: Captura | None = None
        self.scripts = 0
        self.casca = False

    def fechar_bloco(self) -> None:
        texto = limpar("".join(self.partes)).rstrip("| ")
        texto = texto[1:].lstrip() if texto.startswith("|") else texto
        prefixo, self.prefixo, self.partes = self.prefixo, "", []
        sobra = max(0, MAX_TEXTO - self.tamanho)
        if len(texto) > sobra:
            self.pagina.texto_incompleto = True
        bloco = prefixo + texto[:sobra]
        if texto[:sobra] and self.pagina.blocos[-1:] != [bloco]:
            self.pagina.blocos.append(bloco)
            self.tamanho += len(bloco) + 1

    def ligar(self, texto: str, destino: str, tipo: str) -> None:
        url = url_absoluta(destino, self.base)
        if not url:
            return
        rotulo = limpar(texto)[:MAX_ROTULO]
        if url in self.vistos:
            link, rotulos = self.vistos[url]
            if rotulo and rotulo not in rotulos and len(rotulos) < 3:
                rotulos.append(rotulo)
                link["texto"] = " / ".join(rotulos)
            return
        if len(self.vistos) >= MAX_LINKS:
            self.pagina.links_cortados = True
            return
        link = {"texto": rotulo, "url": url, "tipo": tipo}
        self.vistos[url] = (link, [rotulo] if rotulo else [])
        self.pagina.links.append(link)

    def fechar_ancora(self) -> None:
        ancora, self.ancora = self.ancora, None
        if ancora:
            self.ligar(ancora.texto(), ancora.destino, "link")

    def handle_data(self, data: str) -> None:
        if self.pulado:
            self.partes_puladas.append(data)
            return
        self.partes.append(data)
        if self.ancora:
            self.ancora.partes.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.pulado:
            if tag == self.pulado:
                self.fechar_pulado()
            return
        if tag == "a":
            self.fechar_ancora()
        elif tag in ("td", "th"):
            self.partes.append(" | ")
        elif BLOCO.fullmatch(tag):
            self.fechar_bloco()
        elif tag == "head":
            self.partes = []

    def fechar_pulado(self) -> None:
        tag, self.pulado = self.pulado, ""
        texto = "".join(self.partes_puladas)
        if tag == "title":
            self.pagina.titulo = self.pagina.titulo or limpar(texto)[:300]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.pulado:
            return
        atributos = {nome: valor or "" for nome, valor in reversed(attrs)}
        if PULADO.fullmatch(tag):
            self.pulado, self.partes_puladas = tag, []
            self.scripts += tag == "script"
            self.casca = self.casca or tag == "noscript"
            return
        self.abrir(tag, atributos)
        if BLOCO.fullmatch(tag):
            self.fechar_bloco()
            if tag == "li":
                self.prefixo = "- "
            elif tag[1:].isdigit():
                self.prefixo = "#" * int(tag[1]) + " "

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.pulado:
            return
        self.handle_starttag(tag, attrs)
        if tag == "svg":
            self.handle_endtag(tag)
        elif self.pulado:
            self.set_cdata_mode(tag)

    def abrir(self, tag: str, atributos: Atributos) -> None:
        if tag == "a":
            self.fechar_ancora()
            if "href" in atributos:
                rotulo = primeiro(atributos, "aria-label", "title")
                self.ancora = Captura(atributos["href"], rotulo)
        if tag == "img":
            if self.ancora and not self.ancora.alternativo:
                self.ancora.alternativo = atributos.get("alt", "")[:MAX_ROTULO]
        elif tag == "meta":
            self.abrir_meta(atributos)
        elif tag == "base":
            base = url_absoluta(atributos.get("href", ""), self.base) or ""
            self.base = base if base.startswith("http") else self.base
        elif tag == "iframe":
            titulo = atributos.get("title", "")
            nome = f"Conteúdo incorporado: {titulo}" if titulo else "Conteúdo incorporado (iframe)"
            self.ligar(nome, atributos.get("src", ""), "link")
        elif tag == "div" and CASCA.fullmatch(atributos.get("id", "")):
            self.casca = True

    def abrir_meta(self, atributos: Atributos) -> None:
        chave = primeiro(atributos, "name", "property", "http-equiv").lower()
        conteudo = limpar(atributos.get("content", "")[:4_000])
        if chave in ("description", "og:description"):
            self.pagina.descricao = self.pagina.descricao or conteudo[:500]
        elif chave == "og:title":
            self.titulo_social = self.titulo_social or conteudo[:300]
        elif chave == "refresh" and (achado := REDIRECIONA.fullmatch(conteudo)):
            self.ligar("Redirecionamento automático da página", achado[1], "link")


def ler_html(html: str, base: str = "") -> Pagina:
    leitor = LeitorHTML(base)
    leitor.feed(html)
    leitor.close()
    leitor.fechar_ancora()
    leitor.fechar_bloco()
    pagina = leitor.pagina
    pagina.titulo = pagina.titulo or leitor.titulo_social
    pouco = sum(map(len, pagina.blocos)) < POUCO_TEXTO
    pagina.montada_por_js = pouco and (leitor.casca or leitor.scripts >= MUITOS_SCRIPTS)
    return pagina
