# athena-backend

Athena V2 · agente de atendimento GEX (Python 3.14, uv, FastAPI, AgentOS do Agno, Postgres/PgVector).

## Rodar local

Com Docker, sobe o Postgres com pgvector e a API:

```bash
docker compose up --build
```

Sem Docker, com [uv](https://docs.astral.sh/uv/) e um Postgres rodando:

```bash
uv sync
cp .env.example .env
uv run alembic upgrade head
uv run uvicorn athena.main:app --reload
```

A API sobe em `http://127.0.0.1:8000`. `GET /health` responde `{"status":"ok"}`. As migrations criam o schema `athena`; as tabelas do Agno ficam no schema `ai`. No Docker, o container da API roda as migrations antes de subir, com trava para uma réplica por vez.

## Produção

Roda no Dokploy a partir do `Dockerfile`. As variáveis, com dono e origem, estão em [docs/variaveis.md](docs/variaveis.md). `ATHENA_PAPEL` (`api` ou `worker`) define quais são obrigatórias, e com `ATHENA_AMBIENTE=producao` o serviço recusa subir se faltar alguma. As rotas `/v1/*` usam o login da Athena. O worker roda com `python -m athena.worker` e `ATHENA_PAPEL=worker`; sem caixa em `ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO`, sem token ou endereço do Chatwoot ou sem chave do OpenRouter, ele fica parado, diz o motivo no log e não pega item da fila. Ele não roda migrations: suba a API antes. Na parada, o item em curso volta para a fila e uma nota em gravação termina antes de o processo sair: dê ao container ao menos 90 s de tolerância. O comando `chill` confere as variáveis e deixa o container parado.

## Atendimento

`POST /v1/webhooks/chatwoot` confere a assinatura e guarda os ids na fila. Um sistema interno pode avisar da mesma mensagem com `Authorization: Bearer` e o token de `ATHENA_WEBHOOK_TOKEN_INTERNO`; sem token configurado, esse caminho recusa tudo. O worker espera `ATHENA_DEBOUNCE_SEGUNDOS` (padrão 10) antes de pegar a mensagem: as da mesma conversa que chegam nesse intervalo são atendidas juntas, uma vez, pela última, depois que todas cumprem a espera, e as anteriores ficam como `agrupada`, em evento `passo`, sem gastar IA; o desfecho delas é o da mensagem que as atendeu, e o alerta de conversa sem desfecho segue esse vínculo. O worker lê a conversa no Chatwoot e roda o fluxo: guarda, classificar e buscar o pedido em paralelo, célula e risco, conhecimento, oferta, redigir, checar e decidir. O resultado é no máximo uma nota privada por mensagem; nada vai ao cliente. A nota sai em Markdown do Chatwoot: abre com o título `🧠 **Classificação Athena**` e segue em seções com título em negrito e ícone, só as que têm conteúdo, nesta ordem: `Classificação` (motivo, célula, prioridade, time e orientação de repasse), `Pedido` (situação e oferta), `O que mudou`, `Atenção` (a razão de o caso ir a uma pessoa, a falta apontada pelo redator, etiquetas não confirmadas e o aviso de nota reduzida) e `Resposta sugerida`, com o texto como citação. Cada dado aparece uma vez só: quando a razão da seção `Atenção` já é a dúvida do motivo, do pedido ou da oferta, a linha do dado sai sem a marca `a confirmar` ou `precisa de uma pessoa`. A primeira leitura da conversa gera nota. Depois, só há nota nova quando muda o motivo (o confirmado ou, sem confiança alta, o provável), a célula ou a confiança, ou quando a prioridade sobe, e a nota traz a seção `O que mudou`, mesmo com texto sugerido; nos outros casos o worker atualiza só os atributos `ia_*` e a passada termina como `sem_mudanca`, em evento `passo`. Há duas exceções nessa passada sem nota: se a trava de conteúdo recusa os atributos, ela termina como `sem_mudanca` sem atualizar os atributos; se o Chatwoot não confirma uma etiqueta pedida (a principal `athena-ai`, a de canal ou a `ia-fraude`), ela termina como `devolvida_humano`, com o motivo `sem_etiqueta`, sem nota. A comparação usa a última leitura que a Athena terminou de gravar, guardada em `athena.chatwoot_gravacoes`. Mensagem repetida, em rajada ou acima do teto de custo para na guarda, sem nota. A guarda também conta as conversas novas do mesmo contato nos eventos da Athena: a partir de 5 em 1 hora ou de 10 no dia UTC (`ATHENA_RAJADA_CONVERSAS_HORA` e `ATHENA_RAJADA_CONVERSAS_DIA`), só a primeira conversa da janela passa pelo agente; as outras param na guarda com o motivo `rajada_contato`, sem gastar IA. Na primeira mensagem da conversa barrada, o worker grava `ia_prioridade` `P0` e uma nota privada que entrega o contato a uma pessoa, com o mesmo título e a seção `Contato em rajada`. A guarda barra também a conversa duplicada: o mesmo contato já tem outra conversa aberta, ou aberta nas últimas 24 horas mesmo que já resolvida, criada antes desta; o texto não conta. O worker lê as conversas do contato no Chatwoot, em todas as caixas da conta, ao carregar a conversa nova (não na reclassificação por troca de time), com prazo próprio, e a original é a mais antiga delas; a escrita continua só nas caixas de atendimento; a ordem é a da criação no Chatwoot, então de duas conversas lidas ao mesmo tempo só a mais nova é barrada. Se a leitura das conversas do contato falha, ou a lista vem cortada (o Chatwoot devolve até 20) sem achar a original, a conversa segue sem a regra, e a guarda registra na trilha duplicadoSemChecagem com leitura_falhou ou lista_cortada. O contato acima do teto de custo vai para uma pessoa antes da checagem de duplicado. Quando o P0 da rajada é gravado na original, ele também entra na leitura guardada dela, e uma reclassificação seguinte da original mantém o P0. Se a original não aceita o P0, ele fica na própria conversa barrada. A duplicada para com o motivo `conversa_duplicada`, e a primeira mensagem dela recebe a etiqueta `duplicado` e uma nota privada com o mesmo título e a seção `Conversa duplicada`, que traz o link da conversa original; se o contato também está em rajada, `ia_prioridade` `P0` vai para a conversa original; com `ATHENA_CHATWOOT_RESOLVER_DUPLICADO=true`, o worker também resolve a conversa. Essas escritas passam pelas mesmas travas da nota: só com `ATHENA_CHATWOOT_ESCRITA` ligada e só nas caixas de atendimento. Remetente de sistema (`ATHENA_REMETENTES_DE_SISTEMA`) fica fora dessas regras e do teto de custo por contato. `athena/agentes/ligacoes.py` liga cada passo à ferramenta real.

- **Escrita desligada** (`ATHENA_CHATWOOT_ESCRITA=false`, o padrão): o fluxo roda e termina sem nota.
- **Célula 48H:** a conversa com um código da 48H no assunto do e-mail ou no texto de uma mensagem pública, da atendida para trás (`RCV48H`, `SSLM48H`, `SDT48H`, `GMT48H`), com o atributo `celula_48h_codigo` preenchido ou com uma etiqueta de `ATHENA_CHATWOOT_ETIQUETAS_48H` para na guarda, antes de gastar IA e sem nenhuma escrita. O desfecho fica na trilha como `devolvida_humano`, com o motivo `celula_48h`.
- **Célula:** a conversa da 48H é da 48H. Nas outras, a célula vem de uma pergunta direta ao Jev, com três opções: BackOffice, Retenção e SAC. A pergunta fica em `catalogo/celula.yaml`, fora do catálogo da POC, com os cortes dela (alta a partir de 0,85). O Jev lê só a última mensagem do cliente com texto, e o e-mail encaminhado entra aberto, sem as marcas de citação. Resposta na faixa `alta` define a célula. A exceção é a conversa com mais de uma mensagem do cliente: a resposta não rebaixa a célula da regra por motivo (BackOffice acima de Retenção, Retenção acima de SAC), e a resposta SAC não vale quando o motivo está fora da faixa `alta`. Nesses casos vale a regra por motivo, e a conversa não recebe time. A célula já gravada em `ia_celula` também não baixa numa leitura seguinte: de BackOffice a conversa não volta para Retenção nem SAC, e de Retenção não volta para SAC; subir pode. A oferta de retenção segue sempre a regra por motivo, não a célula lida. Sem resposta na faixa `alta`, ou com falha do modelo nessa pergunta, vale a regra por motivo, na ordem BackOffice, Retenção e SAC. Nessa regra, BackOffice é o acompanhamento de reembolso de quem já devolveu (submotivos `informa_devolucao`, `reembolso_nao_recebido` e `reembolso_menor`) e o acompanhamento sem submotivo lido; Retenção são os motivos de quem pediu cancelamento ou reembolso e o acompanhamento com outro submotivo; o resto fica no SAC. Motivo lido fora da faixa `alta` vai para o SAC. Submotivo lido fora da faixa `alta` conta como sem submotivo: no acompanhamento de reembolso, a célula é BackOffice. O acompanhamento de reembolso não recebe oferta de retenção, em nenhuma célula.
- **Texto lido na classificação:** o motivo e o submotivo são lidos só nas mensagens do cliente, em ordem. As respostas do agente não entram no texto que vai ao Jev.
- **Etiqueta de canal e time:** com a escrita ligada, o passo de decisão manda a etiqueta principal `athena-ai`, em toda conversa classificada, a etiqueta de canal (`sms` ou `email`; WhatsApp não tem etiqueta) e o time de `ATHENA_CHATWOOT_TIMES`: o da célula, quando o motivo está na faixa alta (a célula lida pelo Jev na faixa alta, ou a da regra por motivo quando o Jev não lê a célula) ou quando a conversa já tem uma célula gravada em `ia_celula` acima do SAC, que nunca desce; na dúvida (motivo fora da faixa alta e sem célula gravada acima do SAC), o do SAC, mesmo que o Jev leia outra célula, com o aviso `a célula precisa ser confirmada` na seção `Atenção`, que continua ali quando o time não é atribuído. O time só entra em conversa que ainda não tem time nem agente responsável (trocar o time no Chatwoot tira o agente que não é do time novo), e o agente é conferido de novo na releitura feita logo antes de gravar o time e, em conversa de SMS, só quando a célula é Retenção: time posto por pessoa ou automação fica como está, e por isso a Athena nunca leva uma conversa de Retenção para o SAC. A seção `Classificação` da nota privada ganha a linha `Time`, que diz se a Athena atribuiu o time ou a razão de não atribuir. Quando o time fica como está, por já haver time ou agente, e a célula fora da dúvida pede outro time, a mesma seção ganha a linha `Orientação`, que manda repassar a conversa para o time da célula; em conversa de SMS, só quando a célula é Retenção. Na passada sem nota, o time ainda é atribuído quando a célula passa a ser lida na faixa alta. Na passada com nota, etiqueta que o Chatwoot não confirma vira aviso na seção `Atenção`, e time não confirmado aparece na linha `Time`; os atributos e a nota saem assim mesmo. Na passada sem mudança não há nota: com uma etiqueta pedida sem confirmação, a decisão é `devolvida_humano`, com o motivo `sem_etiqueta`. Etiqueta que o Chatwoot aceita mas a releitura não mostra não fica registrada como posta, e a gravação seguinte tenta de novo. `ATHENA_CHATWOOT_CAIXAS_SMS` lista as caixas de SMS do tipo API.
- **Pedido:** vem só da prata do lake, dos últimos 400 dias, com filtro de dia e valores por parâmetro. A carga é diária: compra, estorno e envio do dia não aparecem. Cada consulta leva de 4 a 10 segundos mais a fila do workgroup, e o prazo de 15 segundos conta os dois: fila longa também sai como não consultado. A Athena não guarda nada, mas o resultado de cada consulta (códigos, id do cliente em hash e rastreio) fica na saída do workgroup, no S3.
- **ClickBank:** em 30/11/2026, a prata não tinha compra depois de 19/08/2026 nem envio depois de 20/08/2026. Pedido mais novo que isso sai como não achado, e não como não consultado.
- **Grupo com mais de um cliente:** o pedido mostra só os itens e estornos do dono do item principal. O código de outro cliente, ou o do grupo quando não é de um item do dono, não abre o caso.
- **Rastreio:** a prata só diz `processado` ou `nao_processado`; não diz se entregou. PerfectPay não tem rastreio.
- **Sem lake:** o pedido sai como não consultado e o caso vai para uma pessoa.
- **Lake fora ou lento:** o pedido também sai como não consultado, sem repetir o que já foi pago. Com o pedido achado, a ficha, o rastreio ou o resumo que falhar sai na nota como não consultado, e o caso vai para uma pessoa.
- **Modelo fora na busca do pedido:** o item volta para a fila; na quarta tentativa, o pedido sai como não consultado.
- **Redator fora ou lento:** o item volta para a fila; na quarta tentativa, a nota sai sem texto.
- **Nota que saiu pública:** o item morre com alerta grave e a nota nunca é repetida.
- **Assinatura:** o texto sugerido sai com `[nome do analista]`, para quem envia preencher.
- **Trilha:** `GET /v1/agente/eventos?conversa=N`, só para admin, sem texto nem contato do cliente.

`athena/agentes/ferramentas.py` entrega as mesmas ferramentas, só de leitura, para o agente do chat.

Para rodar o worker local, com a API já no ar:

```bash
ATHENA_PAPEL=worker uv run python -m athena.worker
```

## Base de conhecimento

`athena/conhecimento/base.py` monta a base do Agno (Knowledge) sobre PgVector, com busca híbrida em português e registro de conteúdos no mesmo Postgres. O Agno cria as tabelas no schema `ai`, fora das migrations: `ai.conhecimento_vetores` (texto, vetor e metadado de cada trecho), `ai.agno_knowledge` (situação de cada conteúdo) e `ai.agno_schema_versions`.

- **Embedding:** `openai/text-embedding-3-large` com 1536 dimensões, pedido ao OpenRouter pelo mesmo ponto das outras chamadas de IA, com ZDR exigido por requisição. Em 03/12/2026, a chamada de prova com um trecho dos Padrões foi atendida pela Azure e custou US$ 0,00002 (157 tokens).
- **Custo:** a cada resposta aceita do OpenRouter, o embedder passa o custo a quem o montou (`ao_gastar`). Chamada que falha não informa custo.
- **Falha:** com texto vazio, falha do OpenRouter ou vetor de outro tamanho, o embedder levanta erro; nunca devolve vetor vazio. O Agno guarda a falha na situação do conteúdo ao inserir, e `Knowledge.search` devolve lista vazia quando o embedding da pergunta falha.
- **Trocar o modelo ou as dimensões:** remova os conteúdos com `remove_all_content()`, apague `ai.conhecimento_vetores` e insira tudo de novo, porque vetores de modelos diferentes não se comparam. Sem a remoção, os registros de `ai.agno_knowledge` ficam sem vetor.

### Regras salvas no banco

Cada seção dos Padrões é um item. O arquivo `athena/conhecimento/padroes-gex.md` é o ponto de partida; o item salvo em `athena.regras` vence a seção de mesmo título, e título que não está no arquivo entra como seção a mais. Sem item salvo, tudo se comporta como antes: as seções e o texto vêm do arquivo.

- **Quem lê:** a busca por palavras do fluxo e do chat, o texto que o redator recebe com as conferências dele, e o comando de carga. Cada leitura consulta o banco, então a regra salva vale na mensagem seguinte, sem reiniciar nada. Se o banco falhar, a leitura falha; ela não volta ao arquivo em silêncio.
- **Texto do redator:** o redator recebe as seções essenciais e as que a busca escolhe, tiradas das regras atuais (veja "No redator do fluxo"), com o item salvo no lugar da seção do arquivo.
- **Salvar:** `salvar_regra(engine, titulo, texto, por, base)` em `athena/conhecimento/edicao.py` grava o item e uma linha em `athena.regras_historico` (título, texto de antes, texto de depois, quem salvou e quando) na mesma transação. Texto igual ao atual não grava nada e devolve `False`. Título, texto ou autor vazio, texto que é só a linha de título, título acima de 200 caracteres e texto acima de 20.000 são recusados com `RegraInvalida`. Texto sem linha de título ganha uma com o título do item.
- **Base vetorial:** com `base`, a seção é gravada de novo na base antes de a transação fechar. Se a base recusar, nada é salvo e a versão anterior continua na busca. Base ainda sem carga fica vazia: a primeira carga é sempre o comando.
- **Etiqueta:** segue `etiquetas.yaml` pelo título. Item com título fora do arquivo de etiquetas vale para todos os motivos, canais e plataformas.
- **Histórico:** `ler_historico(engine, titulo)` devolve as alterações, da mais recente para a mais antiga. As tabelas vêm da migration `0013`.

### Rotas das regras

Só admins. O contrato está em `openapi/caminhos/conhecimento.yaml` e o código em `athena/api/regras.py`.

- **`GET /v1/agente/regras`:** lista as regras com o texto, quem salvou e quando. Seção que nunca foi salva pelo painel vem com os dois campos nulos.
- **`GET /v1/agente/regras/item?titulo=`:** devolve a regra como está agora, com quem salvou e quando; com `apagada` verdadeiro, o agente não a lê.
- **`PUT /v1/agente/regras/item`:** salva o texto com o e-mail da sessão. Título que só difere de um existente por maiúscula ou acento é recusado, para não criar uma regra duplicada.
- **`DELETE /v1/agente/regras/item?titulo=`:** apaga a regra sem perder o texto; o agente deixa de ler.
- **`POST /v1/agente/regras/restaurar`:** traz de volta uma regra apagada.
- **`POST /v1/agente/regras/original`:** volta os Padrões ao texto do arquivo; as regras criadas pelo painel ficam apagadas, ainda restauráveis. Com a base carregada, o prazo de 60 segundos para regravar as seções é conferido antes de cada uma, e a que já começou termina, então a volta pode passar um pouco disso. Prazo estourado responde 504 `base_sem_tempo`. Em qualquer falha, o banco não muda, mas parte das seções pode já ter trocado na base até a próxima volta ou carga.
- **`GET /v1/agente/regras/historico?titulo=`:** lista as alterações do título, 20 por página.
- **Trilha:** cada mudança com chamada de IA, e cada falha 502, 503 ou 504, grava um evento de `conhecimento` sem conversa, com `acao` (`editar`, `apagar`, `restaurar` ou `original`), a duração e o custo. A volta ao original registra também quantas seções voltaram (`voltaram`) e quantas regras do painel saíram (`sairam`), inclusive quando falha na base. Com o banco fora (503 `indisponivel`), o evento não tem onde ser gravado.
- **Base vetorial:** ao salvar, a rota só monta a base se `ai.conhecimento_vetores` já existir, e a seção só é gravada de novo se a base já tiver carga. A rota não cria a tabela. O embedding usa `ATHENA_OPENROUTER_API_KEY`, com prazo de 8 segundos, e o custo vira um evento `passo` de `conhecimento`, sem conversa.

### Carga

```bash
uv run python -m athena.conhecimento.carga
```

O comando grava cada seção dos Padrões como um documento da base, com as etiquetas de `athena/conhecimento/etiquetas.yaml` no metadado. Ele usa `ATHENA_DATABASE_URL` e `ATHENA_OPENROUTER_API_KEY`, cria as tabelas do schema `ai` se faltarem e envia o texto das regras ao OpenRouter, uma chamada por seção. No container da API, o comando é `python -m athena.conhecimento.carga`.

- **Repetir:** rodar de novo deixa a base igual. Cada seção nova é gravada antes de a versão anterior sair, e seção que saiu do arquivo ou mudou de título é apagada no fim, só quando nenhuma seção falhou. Se o embedding de uma seção falhar, a versão anterior dela continua na busca, mesmo com outro título, e sai na próxima carga sem falha.
- **Resultado:** uma linha `FALHOU` por seção que não ficou gravada, com o título e a causa, e uma linha final com o número de seções, de falhas e de chamadas respondidas e o custo. O código de saída é 0 só quando nada falhou: todas as seções gravadas, sobras apagadas e custo registrado. Arquivo sem seção, título repetido e seção sem título ou sem texto são recusados.
- **Custo:** cada carga grava um evento `passo` de `conhecimento`, sem conversa e sem duração, com o custo somado, o número de seções e o de falhas, mesmo quando para no meio. Ele entra na conferência diária com o OpenRouter e fica fora dos tempos por passo. Chamada que falha não informa custo.
- **Metadado:** `motivos`, `canais`, `plataformas` e `celulas`, sempre em lista. Seção marcada como `todos` leva a marca `todos` e todos os valores conhecidos do campo: os motivos do catálogo, os canais do contrato e as plataformas citadas em alguma etiqueta. `filtro(motivo, canal, plataforma)` monta o filtro da busca no mesmo formato: valor conhecido procura por ele, valor que nenhuma etiqueta cita procura pela marca `todos`.
- **Quando rodar:** depois de mudar o arquivo dos Padrões, as etiquetas ou o catálogo de motivos. Mudança de etiqueta pede a carga inteira, porque a lista das seções gerais depende das plataformas citadas nas outras.
- **Uma seção:** `gravar_secao(base, secao, etiqueta)` grava uma seção com a mesma regra e levanta `SecaoNaoGravada` quando ela não fica gravada. Ela não grava evento: o custo só é registrado se a base for montada com `ao_gastar` e quem chama gravar a medição, como o comando faz.

O fluxo ainda não consulta a base: `buscar_conhecimento` segue na busca por palavras.

### Busca por palavras

`por_palavras` em `athena/ferramentas/conhecimento.py` é a busca do passo de conhecimento do fluxo, que recebe até 5 seções, e da ferramenta `buscar_conhecimento` do chat, que recebe até 3, como a `padroes_ler` da V1. Ela faz o mesmo que `selectSections` do `knowledge.js` da V1 (BM25 com k1 1,2 e b 0,75, título valendo 3 vezes):

- **Palavras:** sem acento e sem maiúscula, com 3 letras ou mais, reduzidas às 5 primeiras letras (reembolso, reembolsar e reembolsos viram `reemb`); números ficam inteiros. Antes, as palavras em inglês do cliente viram a palavra em português (customer vira cliente, order vira pedido, refund vira reembolso). As palavras comuns e as do dia a dia do suporte (pedido, valor, cliente, dados, produto, status, analista) não contam, e palavra presente em mais de 45% das seções também não.
- **Sinônimos por raiz, com direção:** a raiz da esquerda procura também as da direita, com peso 0,6 (por exemplo, `reemb` procura `estor` e `devol`; `taxa` procura `repos` e `devol`; `frasc` procura `unida` e `lacra`; `email` procura `rascu` e `assin`). A lista é a mesma da V1.
- **Pedido de texto:** pergunta que pede resposta, rascunho, e-mail, SMS, macro ou mensagem também procura `rascu`, `estru`, `padra`, `mensa`, `assin` e `ouro`, com peso 0,6, para trazer as seções de estrutura da mensagem.
- **Mensagem anterior:** `EntradaConhecimento.anterior` entra com peso 0,5, para pergunta curta que depende do contexto ("e quanto eu recebo?"). No fluxo, a etapa passa a fala anterior do cliente. No chat, o modelo passa a pergunta anterior do analista, como a V1.
- **Corte:** sem seção com nota 3 ou mais, nada volta (pergunta de dado, não de regra). Entram só as seções com pelo menos 40% da nota da melhor, até 5, e até 9.000 caracteres somados.
- **Espelho da V1 (05/12):** nas 50 perguntas do gabarito e em 8 perguntas comuns de suporte, a V2 devolve as mesmas seções, na mesma ordem, que a V1 sobre o mesmo `padroes-gex.md` (58 de 58).
- **Abrir pelo título:** a ferramenta também recebe `secoes`, até 6 títulos ou partes de título, com 3 letras ou mais (sem acento e sem diferença de maiúscula: título igual, depois título com uma palavra que começa pelo pedido, depois pedido que contém o título). As seções abertas vêm primeiro, sem repetir as achadas pela pergunta. A lista final do chat fica em até 3 trechos e 9.000 caracteres, contando as abertas; a seção aberta que não coube volta em `cortadas`, para o modelo pedir em outra chamada. O pedido que não abriu volta em `nao_abertas`; nesse caso, ou sem nenhum trecho, a saída traz em `disponiveis` todos os títulos atuais.
- **No redator do fluxo:** como o `writer.js` da V1, o redator recebe as seções essenciais (padrão de rascunho, regras de ouro, base da oferta, ordem no primeiro contato, garantia, falhas críticas e a estrutura da mensagem das Diretrizes, de A a F), a seção SMS quando o canal é SMS e as até 5 seções que a etapa de conhecimento achou. O arquivo inteiro não vai mais ao redator.

## Leva semanal das leituras incertas

```bash
uv run python -m athena.eventos.leva > leva.csv
```

O comando lê os eventos `classificada` e não chama IA, Chatwoot nem lake. Ele usa `ATHENA_DATABASE_URL` e não grava nada no banco. No container da API, o comando é `python -m athena.eventos.leva`.

- **Leva:** sai na saída padrão, em CSV, com uma linha por conversa que teve leitura na faixa `a_confirmar` ou `indefinido` na semana. A linha traz a última leitura incerta da conversa: `semana`, `conversaId`, `lidaEmUtc`, `faixa`, `provavel`, `versaoCatalogo` e `leiturasIncertas` (quantas leituras incertas a conversa teve na semana). A coluna `motivoConferido` sai vazia, para quem confere preencher. O comando não envia a leva a ninguém.
- **Sem dado pessoal:** a leva só tem número de conversa, data e códigos do catálogo. Os eventos não guardam texto de cliente.
- **Semana:** de segunda a domingo, em UTC. Sem `--semana`, vale a última semana fechada; `--semana AAAA-MM-DD` aceita qualquer dia da semana pedida, da mais antiga ainda guardada (`ATHENA_EVENTOS_RETENCAO_DIAS`) até a semana em curso.
- **% de leituras incertas:** sai na saída de erro, uma linha por semana, das `--semanas` (padrão 8) que terminam na semana da leva: leituras com faixa, leituras incertas, o percentual e as leituras sem faixa, que ficam fora da conta. Semana sem leitura aparece como `sem leitura`, e a semana em curso vem marcada. Quando a guarda dos eventos não alcança todas as semanas pedidas, o comando avisa quantas couberam.
- **Falha:** semana fora dos limites, `--semanas` menor que 1 ou banco sem resposta saem com `FALHOU`, código 1 e sem CSV.

## Verificações

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Os testes de banco só rodam com `ATHENA_TEST_DATABASE_URL` apontando para um Postgres descartável, com nome terminado em `_teste` ou `_test` (por exemplo `postgresql+psycopg://athena:athena@127.0.0.1:5432/athena_teste`). Eles apagam e recriam tabelas, e recusam qualquer outro nome. A variável pode vir do ambiente ou do `.env`.

A CI roda ruff, pytest e gitleaks em toda PR para `development` e `main`.

## Saúde

`uv run python -m athena.saude` testa Postgres com PgVector, Chatwoot, lake e OpenRouter com ZDR, sem alterar dados e sem dado de cliente. Sai com código 0 só quando os quatro passam; chave que ainda não existe aparece como `PENDENTE`.

## Fluxo git

- `main` é produção e `development` é integração; as duas só recebem código por PR.
- Cada issue tem uma branch curta `feature/`, `fix/` ou `chore/`, criada de `development`.
- Commits seguem Conventional Commits e cada PR soma até 300 linhas, sem contar lockfiles.
- A PR entra em `development` por squash, com CI verde; a release vai de `development` para `main` com tag semver.
- As regras completas estão na skill `gex-fluxo-git`.
