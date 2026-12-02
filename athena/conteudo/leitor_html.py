import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from athena.conteudo.links import (
    Link,
    cortar_fim,
    e_checkout,
    oferta_da_url,
    oferta_do_texto,
    url_absoluta,
)
from athena.conteudo.pagina import MAX_LINKS, MAX_TEXTO, Pagina, limpar

Atributos = dict[str, str]

MAX_ROTULO = 160
MAX_SCRIPT = 300_000
MAX_DO_SCRIPT = 30
MAX_BOTOES = 20
MAX_CLICAVEIS = 20
POUCO_TEXTO = 250
MUITOS_SCRIPTS = 3
BLOCO = re.compile(
    "p|div|section|article|header|footer|main|aside|nav|ul|ol|li|table|thead|tbody|tfoot|tr|"
    "caption|h[1-6]|br|hr|blockquote|pre|form|figure|figcaption|details|summary|dl|dt|dd|address|"
    "fieldset|option|center|body|html"
)
VAZIO = re.compile("area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr")
PULADO = re.compile("script|style|noscript|textarea|svg|template|title")
DESTINOS_DE_CLIQUE = ("data-href", "data-url", "data-link", "formaction")
CASCA = re.compile(r"root|app|__next|__nuxt|svelte|q-app", re.IGNORECASE)
PARECE_BOTAO = re.compile(r"(?:^|[\s_-])(?:btn|button|cta)(?:[\s_-]|$)", re.IGNORECASE)
ESTILO_ESCONDIDO = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
CLASSE_ESCONDIDA = re.compile(
    r"(?:^|\s)(?:hidden|hide|hidden-xs|hidden-sm|hidden-md|hidden-lg|d-none|is-hidden|invisible|"
    r"visually-hidden|sr-only|collapse|elementor-hidden-desktop|elementor-hidden-mobile)(?:\s|$)",
    re.IGNORECASE,
)
REDIRECIONA = re.compile(r"[\d.]* ?[;,] ?(?:url ?= ?)?['\"]?([^'\"]+)['\"]?", re.IGNORECASE)
CLIQUE = re.compile(
    r"(?:location(?:\.href)?\s*=\s*|location\.(?:assign|replace)\(\s*|window\.open\(\s*)"
    r"([\"'`])([^\"'`]{1,2000})\1",
    re.IGNORECASE,
)
URL_ENTRE_ASPAS = re.compile(r"([\"'`])((?:https?:)?//[^\"'`\s]{3,2000})\1", re.IGNORECASE)
URL_NO_SCRIPT = re.compile(r"https?://[^\s\"'`<>\\)]{4,2000}")


@dataclass
class Captura:
    destino: str = ""
    rotulo: str = ""
    tag: str = ""
    alternativo: str = ""
    botao: bool = False
    partes: list[str] = field(default_factory=list)
    profundidade: int = 1

    def texto(self) -> str:
        textos = map(limpar, ("".join(self.partes), self.alternativo, self.rotulo))
        return next(filter(None, textos), "")


def escondido(atributos: Atributos) -> bool:
    return (
        "hidden" in atributos
        or atributos.get("aria-hidden", "").lower() == "true"
        or bool(ESTILO_ESCONDIDO.search(atributos.get("style", "")[:500]))
        or bool(CLASSE_ESCONDIDA.search(atributos.get("class", "")[:500]))
    )


def primeiro(atributos: Atributos, *nomes: str) -> str:
    return next(filter(None, map(atributos.get, nomes)), "")


def destino_do_clique(atributos: Atributos) -> str:
    codigo = atributos.get("onclick", "")[:5_000]
    achado = CLIQUE.search(codigo) or URL_ENTRE_ASPAS.search(codigo)
    return primeiro(atributos, *DESTINOS_DE_CLIQUE) or (achado[2] if achado else "")


class LeitorHTML(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__()
        self.pagina = Pagina()
        self.base = base
        self.titulo_social = ""
        self.pulado = ""
        self.partes_puladas: list[str] = []
        self.script_proprio = False
        self.partes: list[str] = []
        self.prefixo = ""
        self.tamanho = 0
        self.vistos: dict[str, tuple[Link, list[str]]] = {}
        self.desde_a_oferta: list[str] = []
        self.ancora: Captura | None = None
        self.botao: Captura | None = None
        self.formulario: Captura | None = None
        self.clicaveis: list[Captura] = []
        self.escondidos: list[Captura] = []
        self.scripts = self.do_script = 0
        self.casca = False

    def fechar_bloco(self) -> None:
        self.desde_a_oferta.append("\n")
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

    def ligar(self, texto: str, destino: str, tipo: str, origem: str = "") -> bool:
        url = url_absoluta(destino, self.base)
        if not url:
            return False
        rotulo, oculto = limpar(texto)[:MAX_ROTULO], bool(self.escondidos)
        if url in self.vistos:
            link, rotulos = self.vistos[url]
            if rotulo and rotulo not in rotulos and len(rotulos) < 3:
                rotulos.append(rotulo)
                link["texto"] = " / ".join(rotulos)
            if tipo == "botao" and link["tipo"] == "link":
                link["tipo"] = "botao"
            if not oculto and not origem:
                link.pop("oculto", None)
                link.pop("origem", None)
            return True
        if len(self.vistos) >= MAX_LINKS:
            self.pagina.links_cortados = True
            return False
        link = {"texto": rotulo, "url": url, "tipo": tipo}
        if e_checkout(url):
            link["checkout"] = True
            if not origem:
                recente = "".join(self.desde_a_oferta)
                if oferta := oferta_do_texto(recente) or oferta_da_url(url):
                    link["oferta"] = oferta
                self.desde_a_oferta = []
        if oculto:
            link["oculto"] = True
        if origem:
            link["origem"] = origem
        self.vistos[url] = (link, [rotulo] if rotulo else [])
        self.pagina.links.append(link)
        return True

    def fechar_ancora(self) -> None:
        ancora, self.ancora = self.ancora, None
        if ancora:
            self.ligar(ancora.texto(), ancora.destino, "botao" if ancora.botao else "link")

    def fechar_botao(self) -> None:
        botao, self.botao = self.botao, None
        if not botao:
            return
        texto, sem_link = botao.texto()[:MAX_ROTULO], self.pagina.botoes_sem_link
        if self.ancora:
            self.ancora.botao = True
        elif botao.destino:
            self.ligar(texto, botao.destino, "botao")
        elif self.formulario and botao.botao:
            self.formulario.rotulo = self.formulario.rotulo or texto
        elif texto and texto not in sem_link and len(sem_link) < MAX_BOTOES:
            sem_link.append(texto)

    def fechar_formulario(self) -> None:
        formulario, self.formulario = self.formulario, None
        if formulario:
            self.ligar(formulario.rotulo or "Formulário", formulario.destino, "formulario")

    def ler_script(self, codigo: str) -> None:
        codigo = codigo[:MAX_SCRIPT].replace("\\/", "/").replace("\\u0026", "&")
        for achado in URL_NO_SCRIPT.finditer(codigo):
            url = cortar_fim(achado[0])
            if self.do_script < MAX_DO_SCRIPT and e_checkout(url):
                rotulo = "Link de checkout no script da página"
                self.do_script += self.ligar(rotulo, url, "link", "script")

    def handle_data(self, data: str) -> None:
        if self.pulado:
            self.partes_puladas.append(data)
            return
        self.partes.append(data)
        self.desde_a_oferta.append(data)
        for captura in (self.ancora, self.botao, *self.clicaveis):
            if captura:
                captura.partes.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.pulado:
            if tag == self.pulado:
                self.fechar_pulado()
            return
        if tag == "a":
            self.fechar_ancora()
        elif tag == "button":
            self.fechar_botao()
        elif tag in ("td", "th"):
            self.partes.append(" | ")
            self.desde_a_oferta.append(" | ")
        elif BLOCO.fullmatch(tag):
            self.fechar_bloco()
            if tag == "form":
                self.fechar_formulario()
        elif tag == "head":
            self.partes = []
        self.descer(tag)

    def descer(self, tag: str) -> None:
        for captura in [c for c in (*self.escondidos, *self.clicaveis) if c.tag == tag]:
            captura.profundidade -= 1
        self.fechar_clicaveis([c for c in self.clicaveis if not c.profundidade])
        self.escondidos = [c for c in self.escondidos if c.profundidade]

    def fechar_clicaveis(self, fechados: list[Captura]) -> None:
        for clicavel in fechados:
            self.clicaveis.remove(clicavel)
            self.ligar(clicavel.texto(), clicavel.destino, "botao")

    def fechar_pulado(self) -> None:
        tag, self.pulado = self.pulado, ""
        texto = "".join(self.partes_puladas)
        if tag == "title":
            self.pagina.titulo = self.pagina.titulo or limpar(texto)[:300]
        elif self.script_proprio:
            self.ler_script(texto)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.pulado:
            return
        atributos = {nome: valor or "" for nome, valor in reversed(attrs)}
        if PULADO.fullmatch(tag):
            self.pulado, self.partes_puladas = tag, []
            self.script_proprio = tag == "script" and "src" not in atributos
            self.scripts += tag == "script"
            self.casca = self.casca or tag == "noscript"
            return
        if not VAZIO.fullmatch(tag):
            for captura in (*self.escondidos, *self.clicaveis):
                captura.profundidade += captura.tag == tag
            if escondido(atributos):
                self.escondidos.append(Captura(tag=tag))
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
        else:
            self.descer(tag)

    def abrir(self, tag: str, atributos: Atributos) -> None:
        rotulo = primeiro(atributos, "aria-label", "title")
        clique = destino_do_clique(atributos)
        if tag == "a":
            self.fechar_ancora()
            href = atributos.get("href", "")
            destino = clique if clique and not url_absoluta(href, self.base) else href
            if "href" in atributos or clique:
                classe = bool(PARECE_BOTAO.search(atributos.get("class", "")[:500]))
                botao = classe or atributos.get("role") == "button" or destino != href
                self.ancora = Captura(destino, rotulo, botao=botao)
        elif tag == "button":
            self.fechar_botao()
            envia = atributos.get("type", "submit").lower() == "submit"
            self.botao = Captura(clique, rotulo or atributos.get("value", ""), botao=envia)
        elif tag == "form":
            self.fechar_bloco()
            self.fechar_formulario()
            self.formulario = Captura(atributos.get("action", ""), atributos.get("aria-label", ""))
        elif tag == "input":
            self.abrir_entrada(atributos, clique)
        elif clique and VAZIO.fullmatch(tag):
            self.ligar(rotulo or atributos.get("alt", ""), clique, "botao")
        elif clique and len(self.clicaveis) < MAX_CLICAVEIS:
            self.clicaveis.append(Captura(clique, rotulo, tag))
        if tag == "img":
            for captura in (self.ancora, *self.clicaveis):
                if captura and not captura.alternativo:
                    captura.alternativo = atributos.get("alt", "")[:MAX_ROTULO]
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

    def abrir_entrada(self, atributos: Atributos, clique: str) -> None:
        tipo = atributos.get("type", "").lower()
        if tipo not in ("submit", "button", "image"):
            return
        rotulo = primeiro(atributos, "value", "alt", "aria-label")
        if clique:
            self.ligar(rotulo, clique, "botao")
        elif self.formulario and tipo != "button":
            self.formulario.rotulo = self.formulario.rotulo or rotulo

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
    leitor.fechar_botao()
    leitor.fechar_bloco()
    leitor.fechar_formulario()
    leitor.fechar_clicaveis([*leitor.clicaveis])
    pagina = leitor.pagina
    pagina.titulo = pagina.titulo or leitor.titulo_social
    pouco = sum(map(len, pagina.blocos)) < POUCO_TEXTO
    pagina.montada_por_js = pouco and (leitor.casca or leitor.scripts >= MUITOS_SCRIPTS)
    return pagina
