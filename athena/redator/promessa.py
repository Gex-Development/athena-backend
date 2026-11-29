import re

from athena.ferramentas.regras import limpar
from athena.redator.leitura import visivel

ESPACOS = re.compile(r"\s+")
APOSTROFO = re.compile(r"[\u2018\u2019\u201b\u02bc\u2032\u00b4\uff07]|(?<=\w)`(?=\w)")
PALAVRAS = r"(?:[ -](?:[^\W\d]['\w]*+|[$€]?\d+(?:[.,]\d+)*+(?![%\d/\u2044]| of\b| d[aeo]s?\b)))"
ADVERBIO = r"(?: (?:also|then|still|now|just|também|ainda|então))?"
PEDIDO = r"you (?:please )?(?:send|share|tell|confirm|show|forward|provide|attach|explain)\b"
DEVOLVE = (
    r"\bdevolv(?!(?:a|am|er)(?: tod[oa]s)?(?: [oa]s?)?(?: seus?| suas?)?(?: \d+| dois| duas"
    r"| tr[eê]s)? (?:produto|suplemento|frasco|pote|pacote|ite[mn]|unidade)\w*+"
    r"(?! (?:(?:pelo|por|no|do|ao) )?(?:o )?(?:valor|pre[cç]o|total|custo|\$?\d)))"
)
RETURN = (
    r"\breturn(?:s|ing) (?:you|the|all|half|\$?\d)|\breturn (?:you\b|(?:your|the|all|half"
    r"|\$?\d[\d.,]*+)\b(?!(?: of)?(?: the| your)?(?: \d+| two| three)?(?: unused| unopened)?"
    r" (?:products?|supplements?|bottles?|packages?|items?|orders?|unopened)\b"
    r"(?!'s| (?:price|amount|total|value|cost|payment|money|for \$?\d))))"
)
MODAL = re.compile(
    rf"\b(?:can|could|will|shall|would(?= you\b))\b(?!'t| not\b| {PEDIDO})|'ll\b"
    r"|(?<!not )(?<!n't )\b(?:able|going) to\b"
    r"|\b(?:i|we|you|it) (?:may|might|must|should|would(?! like))\b|\b(?:i|we|you)'d(?! like)\b"
    r"|\b(?:how about|what (?:about|if)|do you (?:want|accept)|que tal|e se (?:eu|n[oó]s))\b"
    r"|\bvoc[eê] aceita|(?<!que )\bvoc[eê] (?:quer|gostaria)\b"
    r"|(?<!n[aã]o )\b(?:posso|podemos|consigo|conseguimos|vou|vamos|vai|v[aã]o|devem?"
    r"|(?:ser|ter|receber|ganhar|[df]ar|(?:pag|envi|mand|deposit|credit)ar|devolver)(?:[aá]|[aã]o)"
    r"|pode(?:r[aá])? (?:receber|ter|ganhar)|irei|(?!poder(?:á|ão))\w+[aei]r(?:ei|emos|á|ão))\b",
    re.I,
)
DEVOLUCAO = re.compile(
    r"refund|reimburs|\brepa(?:y|id)|\bback\b|credit(?!o\b|[ /](?:card|or debit|debit))"
    r"|cashback|compens|discount|\boffer|\bgiv(?:e|ing)\b|\b(?:send|pay)(?:ing)? you\b|\byours\b"
    rf"|\b(?:i|we)(?:'re| are|'ve| have)?{ADVERBIO} (?:credit|paid|pay(?:ing)?|return(?:ing)?)\b"
    rf"|\byou(?:'re| are)?{ADVERBIO} (?:get(?:ting)?|receiv(?:e|ing)|keep|earn)\b"
    rf"|\band (?:get|receive) \$?\d|\bwaiv|\bcover|\bdeposit|{RETURN}"
    r"|\b(?:sen[dt]|wir|transfer|put|go|return|arriv|pay(?!ment|able))\w*+(?: \S++){0,3}?"
    rf" (?:to|in|into|on) your{PALAVRAS}?? (?:card|account|bank|paypal)\b"
    rf"|reembols|estorn|{DEVOLVE}|devolu[cç][aã]o d[oe] (?:valor|dinheiro)|ressarc|restitu|de volta"
    r"|(?<!cart[aã]o de )(?<!cart[oõ]es de )(?<!d[eé]bito ou )(?<!compra no )(?<!cobrad[oa] no )"
    r"(?<!cobran[cç]a no )(?<!pag[oa] no )cr[eé]dito|desconto|\bofer|\bdou\b|\bdamos\b|\bisent"
    r"|\bcobrimos\b|\b(?:pago|pagamos|mando|envio|enviamos) (?:a |para )?voc|\bé seus?\b"
    rf"|\bvoc[eê]{ADVERBIO} (?:recebe|ganha|leva|fica com)\b"
    r"|\b(?:issue|releas|approv|liber|aprov)\w*+(?: \S++){0,3}? (?:to|for|para) (?:you|voc)"
    r"|\b(?:envi|mand|transfer|volt|cai)\w*+(?: \S++){0,3}? (?:para|pra|n[ao]|em|ao?)"
    r" (?:[ao] )?(?:seu|sua) (?:cart[aã]o|conta|banco)\b",
    re.I,
)
PEDIDA = (
    r"(?:(?:refunds?|reimbursements?|money[- ]back|back|credit(?![ /](?:card|or debit|debit))"
    r"|cashback|compensation|discounts?|offers?|deposits?|devolu[cç][aã]o|compensa[cç][aã]o"
    r"|ofertas?|de volta|(?<!que )(?<![\d%] )(?:reembolso|estorno|desconto|cr[eé]dito))\b)"
)
CITACAO = (
    r"(?:(?<!if )\byou(?:'ve| have| had)? (?:also |just )?(?:mentioned|saw|said|reported|described"
    r"|told(?: me| us)?|claimed|noticed|asked|requested|wrote|referred)\b"
    r"|(?<!if )\byou(?:'re| are) (?:asking|requesting|looking)\b"
    r"|\b(?:understand|see|know)(?: that)? you(?:'d| would)? (?:want|like|need)\b"
    r"|\b(?:understand|received|read|saw|see|reviewed|noted) your (?:request|message|e-?mail|ticket"
    r"|complaint|concern|question|claim|comment|report)s?\b"
    r"|\b(?:did|could|can)(?: ?not|n't|'t) (?:find|locate|see)\b"
    r"|\b(?:not|n't|un) ?able to (?:find|locate|see)\b"
    rf"|\b(?:could|can|would) {PEDIDO}"
    r"|(?<!se )\bvoc[eê] (?:j[aá] |me |nos )?(?:mencionou|viu|citou|informou|relatou|disse|pediu"
    r"|solicitou|perguntou|escreveu)\b"
    r"|\b(?:entend[oi]|compreend[oi]|vi|sei) que voc[eê] (?:quer|gostaria|deseja|precisa)\b"
    r"|\b(?:entend[oi]|compreend[oi]|recebi|li|vi) (?:o |a )?(?:seu|sua) (?:mensagem|e-?mail"
    r"|solicita[cç][aã]o|reclama[cç][aã]o|d[uú]vida|pergunta|relato|pedido(?= de (?:devolu"
    r"|reembols|estorn|cancel)))\b"
    r"|\bn[aã]o (?:consegui(?:mos)? |consigo )?(?:encontr|localiz|ach(?:ei|ar|amos)|vi\b|ver\b)\w*"
    r"|\b(?:poderia|pode|consegue) (?:me |nos )?(?:enviar|mandar|informar|confirmar|mostrar"
    r"|dizer|explicar)\b)"
)
LIGACAO = (
    r"(?: (?:for|about|to|that|of|an?|the|your|any|me|us|full|partial|total|get|receive|want"
    r"|request|receipt|proof|d[aeo]s?(?! volta)|que|um|uma|[oa]s?|seu|sua|quer|receber|ter|integral"
    r"|parcial|comprovante|[$\d.,%]+|all|half|whole|entire|complete|every(?:thing)?|cent|dollar|penny"
    r"|thirds?|money|amount|value|it|metade|tudo|tod[oa]s?|inteir[oa]|valor|dinheiro"
    r"|(?:return|cancellation|devolu[cç][aã]o|cancelamento) (?:and|e))(?= ))"
)
CITA = re.compile(CITACAO, re.I)
CITA_A_DEVOLUCAO = re.compile(rf"{CITACAO}{LIGACAO}{{1,8}}+ {PEDIDA}", re.I)
CONCLUSAO = re.compile(
    r"approv|aprov|authori[sz]|autoriz|\bgrant|concedid|issued|emitid|processed|processad"
    r"|confirm(?:ed|ad[oa]|o|amos)\b|\b(?:i|we) confirm\b|aceit|concord|combinad|\bhere(?:'s| is)\b"
    r"|\b(?:done|feito|ready|now|agora|today|hoje|entitled|eligible|deserve|happy to|glad to|yes"
    r"|sim|sure|of course|claro|aqui est[aá]|segue|let me(?! know)|deixe|direito|prontos?|pronta"
    r"|enviad[oa]|on (?:its|the) way|a caminho|accept|agree|enough|fair|deal|works? for you"
    r"|ok(?:ay)?|suficiente|justo)\b|(?<!you )\bsent\b|refunded|returned|devolvid|estornad",
    re.I,
)
FRACAO = (
    r"(?:100 ?%|(?<![\d/])(?<!on )(?<!by )(?<!em )(?<!dia )(?:1[/\u2044][2-9]|2[/\u2044][35]"
    r"|3[/\u2044][458]|4[/\u2044]5)(?![\d/]))"
)
PARTE = (
    r"\b(?:half|whole|entire|full|fully|(?<!first of )(?<!at )all|everything|every (?:cent|dollar"
    r"|penny)|double|twice|thirds?(?![ -]party)|quarters?|complete(?= (?:refund|reimburs|amount"
    rf"|value|purchase|order|payment|price))|completely|(?<!refund )total|totally|{FRACAO}"
    r"|metade|inteir[oa]|integral|integralmente|tudo|tod[oa]s?|dobro|ter[cç]os?|total(?:idade|mente)"
    r"|(?:(?<=valor )|(?<=reembolso )|(?<=estorno ))completo)(?!\w)"
    r"(?![ -](?:understand|check|sure|entend|compreend|bem\b))"
    r"(?!(?: (?:of|the|your|[oa]s|d[oa]s|seus|suas))*+ (?:detail|info|update|step|question|detalhe"
    r"|passo|d[uú]vida))"
)
VERBO_FRACO = (
    r"\b(?:return|giv|sen[dt]|pay|get|receiv|receb|envi|mand|pag|offer|cover|credit(?! card)|oferec"
    r"|ofert|dar|deposit|transfer|(?<!the )(?<!this )(?<!your )(?<!any )issu)\w*+"
)
PARTE_DO_VALOR = re.compile(
    rf"\b(?:refund|reimburs|repa(?:y|id)|reembols|estorn|{DEVOLVE}|devolu|restitu|ressarc|de volta)"
    rf"\w*+{PALAVRAS}{{0,3}}?(?: \d)?[ -]{PARTE}"
    rf"|{VERBO_FRACO}{PALAVRAS}{{0,3}}?[ -](?:half|metade|every (?:cent|dollar|penny)|totalidade"
    rf"|thirds|quarters|ter[cç]os|(?:a|one|um)[ -](?:third|quarter|ter[cç]o) (?:of|d[aeo])|{FRACAO}"
    rf"|{PARTE}{PALAVRAS}{{0,3}}? (?:money|amount|value|payment|purchase|price|valor|dinheiro"
    r"|compra|pagamento|preço)|valor (?:integral|inteiro|todo|total|completo))(?!\w)"
    r"|\b(?:pay(?:ing)?|cover(?:ing)?|pag(?:ar|o|amos|ando|arei|aremos)|cobri(?:r|mos))\b"
    rf"{PALAVRAS}{{0,2}}? (?:everything|it all|all of it|tudo)\b"
    rf"|{PARTE}{PALAVRAS}{{0,4}}? (?:refund|reimburs|reembols|estorn|yours\b|de volta|returns? to"
    r"|(?<!get )(?<!come )(?<!be )(?<!write )back\b)",
    re.I,
)
SEPARADOR = re.compile(
    r"(?<!\d)[,.]|[,.](?!\d)|[;:!?()]|\n\s*\n|\s(?:-+|so|then|but|and|então|portanto|mas|e)\s", re.I
)


def legivel(frase: str) -> str:
    return limpar(visivel(APOSTROFO.sub("'", frase)))


def normalizar(frase: str) -> str:
    return ESPACOS.sub(" ", legivel(frase))


def promete(frase: str) -> bool:
    texto = normalizar(frase)
    if MODAL.search(texto) or DEVOLUCAO.search(CITA_A_DEVOLUCAO.sub(" ", texto)):
        return True
    return bool(DEVOLUCAO.search(texto) and CONCLUSAO.search(texto))


def cita_o_cliente(frase: str, posicao: int) -> bool:
    if not 0 <= posicao < len(frase) or promete(frase) or CONCLUSAO.search(normalizar(frase)):
        return False
    texto = legivel(frase)
    lida = len(legivel(frase[:posicao] + "0")) - 1
    fins = (separador.end() for separador in SEPARADOR.finditer(texto))
    inicio = max((fim for fim in fins if fim <= lida), default=0)
    trecho = SEPARADOR.split(texto[inicio:], maxsplit=1)[0]
    return bool(CITA.search(ESPACOS.sub(" ", trecho)))


def promete_parte_do_valor(frase: str) -> bool:
    texto = CITA_A_DEVOLUCAO.sub(" ", normalizar(frase))
    return promete(frase) and bool(PARTE_DO_VALOR.search(texto))
