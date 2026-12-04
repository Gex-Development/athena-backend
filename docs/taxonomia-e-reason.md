# Taxonomia v3.12 e o atributo `reason` do Chatwoot

O `reason` é o atributo de conversa que o atendente preenche à mão no Chatwoot. Ele tem 19 opções em um nível só. A taxonomia v3.12, em `catalogo/v3.4/`, tem 15 motivos e 64 submotivos, e é a que a Athena grava em `ia_motivo` e `ia_submotivo`.

A Athena não lê nem grava o `reason`. Os dois campos convivem: o `reason` segue com o atendente, os campos `ia_*` ficam com a Athena.

## De `reason` para a taxonomia

| `reason` | Motivo | Submotivo |
|---|---|---|
| `no_result` | `produto_nao_funcionou` | `sem_resultado` |
| `dislikes_product` | `produto_nao_funcionou` | `efeito_contrario`, `dificil_de_usar`, `nao_corresponde_descricao` ou `outro` |
| `financial` | `arrependimento` | `aperto_financeiro` |
| `found_cheaper` | `cobranca_preco` | `achou_caro` |
| `upsell_regret` | `cobranca_preco` | `upsell_nao_intencional` |
| `duplicate_or_overcharge` | `cobranca_preco` | `cobranca_repetida` (mesmo valor), `preco_inesperado` (total, taxa ou moeda) ou `upsell_nao_intencional` (item ou quantidade extra) |
| `medical` | `saude` | `interacao_medicamento`, `medico_ou_condicao`, `efeito_colateral`, `alergia_ingrediente` ou `outro` |
| `cancel_order` | `cancelamento_sem_motivo` | sem submotivo |
| `refund_status` | `acompanhamento_reembolso` | `reembolso_nao_recebido`, `instrucoes_devolucao`, `informa_devolucao`, `reembolso_menor`, `cancelamento_nao_respeitado` ou `outro` |
| `not_received` | `entrega_pedido` | `onde_esta_pedido` ou `consta_entregue_nao_recebeu` |
| `tracking` | `entrega_pedido` | `onde_esta_pedido` |
| `wrong_address` | `entrega_pedido` | `endereco` |
| `broken_product` | `entrega_pedido` | `avariado` |
| `wrong_or_missing_items` | `entrega_pedido` | `conteudo_errado` |
| `repurchase` | `compra_checkout` | `quer_comprar` |
| `product_info` | `duvida_uso` | `informacao_produto` ou `dosagem_uso` |
| `coaching` | `duvida_uso` | `bonus_conteudo` |
| `other` | `outro` | sem submotivo |
| `friction_chargeback` | não é motivo | não se aplica |

## Diferenças de regra

- `friction_chargeback` não vira motivo. Na taxonomia, disputa, chargeback e ameaça jurídica são alavanca do cliente (regra `alavanca_nao_e_motivo`). O motivo é a causa por trás, e a ameaça entra no score de risco (`ia_risco`).
- `cancel_order` só equivale a `cancelamento_sem_motivo` quando o cliente não dá motivo nenhum. Se ele explica o cancelamento, vale o motivo explicado (regra `primeira_demanda`).
- `refund_status` só equivale a `acompanhamento_reembolso` quando o caso não mostra o motivo original (regra `caso_vs_acompanhamento`).
- `financial` é aperto do próprio cliente. Reclamação de preço alto vai para `cobranca_preco`.

## O que a taxonomia tem e o `reason` não tem

| Motivo | Submotivos sem opção no `reason` |
|---|---|
| `arrependimento` | `mudou_de_ideia`, `decisao_de_terceiro`, `nao_precisa_mais`, `outro` |
| `cobranca_preco` | `recorrencia_nao_autorizada`, `outro` |
| `confianca_fraude` | todos: `anuncio_enganoso`, `pitch_pos_compra`, `parece_golpe`, `outro` |
| `compra_nao_reconhecida` | todos: `diz_que_nao_pediu`, `terceiro_usou`, `familiar_comprador_vulneravel`, `outro` |
| `entrega_pedido` | `outro` |
| `duvida_uso` | `outro` |
| `compra_checkout` | `falha_pagamento`, `confirmacao_pedido`, `promocao_nao_aplicada`, `outro` |
| `comunicacao_cadastro` | todos: `excesso_contato`, `canal_atendimento`, `dados_cadastrais`, `elogio_feedback`, `outro` |
| `sem_demanda` | todos: `sem_mensagem_cliente`, `resposta_curta`, `vazio_ilegivel`, `outro` |
| `ruido` | todos: `spam_phishing`, `proposta_comercial`, `produto_outra_empresa`, `fora_do_escopo`, `outro` |
