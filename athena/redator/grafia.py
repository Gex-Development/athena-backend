import re
from collections.abc import Sequence

from athena.redator.identificadores import IDENTIFICADOR
from athena.redator.leitura import visivel

PARES = """
acess=access acomodate=accommodate acount=account acounts=accounts actualy=actually
adition=addition aditional=additional adress=address adresses=addresses anoying=annoying
aparent=apparent aparently=apparently apreciate=appreciate apreciated=appreciated asist=assist
asistance=assistance asunto=assunto asured=assured begining=beginning botle=bottle
botles=bottles busines=business bussiness=business comited=committed comitment=commitment
comon=common comunicate=communicate comunication=communication definately=definitely
delivary=delivery dificult=difficult dificulty=difficulty diference=difference
diferent=different discription=description efective=effective eficient=efficient
embarass=embarrass enderesso=endereço finaly=finally garantee=guarantee garanteed=guaranteed
greatful=grateful gumies=gummies gumy=gummy hapen=happen hapened=happened hapens=happens
imediate=immediate imediately=immediately mensagen=mensagem mesage=message mesages=messages
necesary=necessary neccessary=necessary ocasion=occasion ocur=occur ocurred=occurred
oportunity=opportunity pacakge=package packege=package paymant=payment payement=payment
personaly=personally posibility=possibility posible=possible proces=process procesed=processed
procesing=processing profesional=professional realy=really reciept=receipt recieve=receive
recieved=received recipt=receipt recived=received recomend=recommend
recomendation=recommendation recomended=recommended regads=regards regars=regards
responsability=responsibility satisfation=satisfaction setled=settled shiped=shipped
shiping=shipping sincerly=sincerely subjet=subject sucess=success sucessful=successful
sucessfully=successfully suplement=supplement suplements=supplements suply=supply
suport=support suported=supported thier=their tommorow=tomorrow tommorrow=tomorrow
totaly=totally untill=until usualy=usually waranty=warranty warrenty=warranty
wellcome=welcome wich=which
"""
CERTAS = {errada: certa for par in PARES.split() for errada, certa in [par.split("=")]}
LETRAS = "[A-Za-zÀ-ÿ]++"
PALAVRA = re.compile(
    rf"(?<![^\W_])(?<![^\W_][_.])(?<!@){LETRAS}(?![^\W_]|[_.][^\W_]|@|-[\w-]{{0,60}}\.[^\W_])"
    r"(?=(\s+(?i:analyst)\b)?)"
)
PARTE_DO_NOME = re.compile(r"[A-Za-zÀ-ÿ-]{3,}")
LIGACOES = {"dos", "das"}
LETRAS_DA_APRESENTACAO = 40
APRESENTACAO = re.compile(
    r"\b(?:this is|i am|i['\u2019]m|my name is|here is|aqui é(?: [ao])?|sou(?: [ao])?|me chamo"
    r"|meu nome é|em nome de|on behalf of)\s+\Z",
    re.I,
)


def partes_do_nome(nome: str) -> list[str]:
    return [
        parte
        for parte in nome.split()
        if PARTE_DO_NOME.fullmatch(parte) and parte.lower() not in LIGACOES
    ]


def ate_uma_letra(escrita: str, certa: str) -> bool:
    a, b = escrita.lower(), certa.lower()
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    invertida = len(a) >= 2 and a[:2] == b[:2][::-1] and a[2:] == b[2:]
    return invertida or a[1:] == b[1:] or a[1:] == b or a == b[1:]


def onde_se_apresenta(texto: str, inicio: int, fim: int) -> bool:
    antes = texto[texto.rfind("\n", 0, inicio) + 1 : inicio]
    depois = texto[fim:].partition("\n")[0]
    linha_de_assinatura = not antes.strip() and not re.search(r"^[^|]*?[^\W_]", depois)
    return linha_de_assinatura or bool(APRESENTACAO.search(antes[-LETRAS_DA_APRESENTACAO:]))


def cobrir_identificadores(texto: str) -> str:
    def cobrir(achado: re.Match[str]) -> str:
        return "|" * len(achado[0]) if IDENTIFICADOR.search(visivel(achado[0])) else achado[0]

    return re.sub(r"\S+", cobrir, texto)


def corrigir_nome(texto: str, partes: Sequence[str]) -> str:
    if len(partes) < 2:
        return texto
    sequencia = r"[ \t]+(?:(?i:d[aeo]s?)[ \t]+)?".join([f"({LETRAS})"] * len(partes))
    nome = re.compile(rf"(?<![A-Za-zÀ-ÿ])(?={sequencia}(?!['\u2019.-]?\w))")
    for achado in reversed([*nome.finditer(cobrir_identificadores(texto))]):
        parecido = all(map(ate_uma_letra, achado.groups(), partes, strict=True))
        if parecido and onde_se_apresenta(texto, achado.start(1), achado.end(len(partes))):
            for n, certa in reversed([*enumerate(partes, 1)]):
                texto = texto[: achado.start(n)] + certa + texto[achado.end(n) :]
    return texto


def na_mesma_caixa(escrita: str, certa: str) -> str:
    if len(escrita) > 1 and escrita.isupper():
        return certa.upper()
    return certa.capitalize() if escrita[0].isupper() else certa


def corrigir_grafia(texto: str, assinatura: str, palavras: bool = True) -> str:
    texto = corrigir_nome(texto, partes_do_nome(assinatura))
    if not palavras:
        return texto
    for achado in reversed([*PALAVRA.finditer(cobrir_identificadores(texto))]):
        escrita = achado[0].lower()
        certa = "senior" if escrita == "senor" and achado[1] else CERTAS.get(escrita)
        if certa and achado[0] not in assinatura.split():
            certa = na_mesma_caixa(achado[0], certa)
            texto = texto[: achado.start()] + certa + texto[achado.end() :]
    return texto
