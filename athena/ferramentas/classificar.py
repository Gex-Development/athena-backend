from athena.ferramentas.contratos import (
    Classificacao,
    Confianca,
    EntradaClassificacao,
    SaidaClassificacao,
)
from athena.ferramentas.conversa import mensagens_em_ordem
from athena.ia.estruturado import somar
from athena.ia.openrouter import ErroModelo
from athena.sensor.catalogo import Motivo
from athena.sensor.consulta import Consulta, Sensor
from athena.sensor.estado import montar

SEM_FALA = ("sem_demanda", "sem_mensagem_cliente")


def sem_fala_do_cliente(versao: str) -> SaidaClassificacao:
    motivo, submotivo = SEM_FALA
    classificacao = Classificacao(
        motivo=motivo, submotivo=submotivo, confianca=Confianca.ALTA, versao_catalogo=versao
    )
    return SaidaClassificacao(classificacao=classificacao, custo_usd=0.0)


def ler_submotivo(consulta: Consulta, motivo: Motivo) -> tuple[str | None, float | None]:
    resposta = consulta.perguntar(motivo.pergunta)
    codigos = {s.opcao: s.codigo for s in motivo.submotivos}
    alta = resposta.confianca == Confianca.ALTA
    return codigos.get(resposta.opcao or "") if alta else None, resposta.custo_usd


def classificar_conversa(entrada: EntradaClassificacao, sensor: Sensor) -> SaidaClassificacao:
    mensagens = [m for m in mensagens_em_ordem(entrada.falas) if m.autor == "cliente"]
    if not mensagens:
        return sem_fala_do_cliente(sensor.catalogo.versao)
    estado = montar(mensagens, None, entrada.canal, entrada.produto, entrada.resumo_pedido)
    consulta = sensor.abrir(entrada.conversa_id, estado)
    do_motivo = consulta.perguntar("C1")
    motivo = sensor.catalogo.motivo(do_motivo.opcao or "")
    codigo = motivo.codigo if motivo else None
    alta = do_motivo.confianca == Confianca.ALTA
    submotivo, custo, falha = None, do_motivo.custo_usd, None
    if alta and motivo and motivo.pergunta in sensor.catalogo.perguntas:
        try:
            submotivo, do_submotivo = ler_submotivo(consulta, motivo)
            custo = somar(custo, do_submotivo)
        except ErroModelo as erro:
            custo, falha = None, type(erro).__name__
    lida = Classificacao(
        motivo=codigo if alta else None,
        submotivo=submotivo,
        provavel=codigo if do_motivo.confianca == Confianca.A_CONFIRMAR else None,
        confianca=do_motivo.confianca,
        versao_catalogo=sensor.catalogo.versao,
    )
    return SaidaClassificacao(classificacao=lida, custo_usd=custo, falha_do_submotivo=falha)
