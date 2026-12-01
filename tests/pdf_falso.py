from io import BytesIO

from pypdf import PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, NameObject, NullObject, read_object

RECURSOS = b"<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>"


def montar_pdf(paginas, links=(), senha=None, dono=None):
    escritor = PdfWriter()
    for linhas in paginas:
        pagina = escritor.add_blank_page(612, 792)
        pagina[NameObject("/Resources")] = read_object(BytesIO(RECURSOS), None)
        textos = " ".join(f"({linha}) Tj T*" for linha in linhas)
        conteudo = DecodedStreamObject()
        conteudo.set_data(f"BT /F1 12 Tf 72 720 Td 14 TL {textos} ET".encode("latin-1"))
        pagina[NameObject("/Contents")] = escritor._add_object(conteudo.flate_encode())
    for url in links:
        escritor.add_annotation(0, Link(rect=(72, 700, 300, 720), url=url))
        escritor.pages[0]["/Annots"].append(NullObject())
    if senha is not None:
        escritor.encrypt(senha, dono)
    return escritor.write(BytesIO())[1].getvalue()
