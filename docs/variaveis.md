# Variáveis de ambiente

Os valores de produção ficam no Dokploy, no ambiente de cada serviço, e nunca no repositório. O `.env.example` traz todos os nomes. Um teste confere este documento e o `.env.example` contra o código.

- **Obrigatória:** fora do ambiente `local`, o serviço recusa subir sem ela.
- **`ATHENA_AMBIENTE=producao` vem antes de tudo.** A imagem Docker já sobe assim. Em `local`, que é o padrão fora dela, nenhuma outra variável é conferida, a autorização do AgentOS fica desligada e o cookie de sessão sai sem `Secure`.
- **Dono:** quem cria o valor e responde pela troca.
- **Cofre:** as variáveis do Dokploy, separadas por serviço. Só existe o ambiente de produção.

## Serviço e banco

| Variável | Função | Serviço | Obrigatória | Dono | Origem |
|---|---|---|---|---|---|
| `ATHENA_PAPEL` | `api` ou `worker`; define o que é obrigatório | api, worker | Padrão `api` | Backend | Dokploy |
| `ATHENA_AMBIENTE` | `local` ou `producao` | api, worker | Sim | Backend | Dokploy |
| `ATHENA_LOG_LEVEL` | Nível de log | api, worker | Não | Backend | Dokploy |
| `ATHENA_DATABASE_URL` | Postgres com PgVector | api, worker | Sim | Backend | Serviço `athena-db` no Dokploy |
| `AGNO_TELEMETRY` | Desliga a telemetria do Agno | api, worker | Não | Backend | Dockerfile e Dokploy |
| `ATHENA_EVENTOS_RETENCAO_DIAS` | Dias de guarda dos eventos, de 30 a 3650; fora do ambiente `local`, a API apaga os mais velhos na subida e a cada 5 minutos | api | Padrão 180 | Backend | Código |
| `ATHENA_TETO_CONTATO_USD` | Teto de custo de IA por contato no dia UTC; chamada sem custo informado conta US$ 0,01; o worker consulta antes de gastar e, acima do teto, devolve a mensagem a uma pessoa | worker | Padrão 0.50 | Backend | Código |
| `ATHENA_RAJADA_CONVERSAS_HORA` | Conversas novas do mesmo contato em 1 hora que formam rajada; a partir desse número só a primeira conversa da hora passa pelo agente, e as outras param na guarda, sem gastar IA; a conta usa os eventos da Athena, sem ler o Chatwoot | worker | Padrão 5 | Backend | Código |
| `ATHENA_RAJADA_CONVERSAS_DIA` | Conversas novas do mesmo contato no dia UTC que formam rajada; a partir desse número só a primeira conversa do dia passa pelo agente | worker | Padrão 10 | Backend | Código |
| `ATHENA_REMETENTES_DE_SISTEMA` | E-mails ou domínios de remetentes de sistema, separados por vírgula; o domínio vale também para os subdomínios; esses remetentes ficam fora da regra de rajada por contato e do teto de custo por contato; vazia, só com espaços ou só com vírgulas, vale o padrão | worker | Padrão `logicallcs.io,noreply@clickbank.com,support@buygoods.com,support@cartpanda.com` | Backend | Código |
| `ATHENA_LER_AMEACA_DISPUTA` | Liga a leitura da ameaça de disputa (pergunta A5 do catálogo) no passo de risco, na mesma consulta da irritação; custa cerca de US$ 0,0002 por mensagem e conta no teto do contato; em `false`, ou quando a leitura falha, estoura o prazo ou sai sem confiança, o fator fica sem leitura e a nota diz `sem ler: ameaça de disputa` | worker | Padrão `true` | Backend | Dokploy |
| `ATHENA_TEST_DATABASE_URL` | Banco descartável dos testes | dev, CI | Não | Backend | Máquina local e CI |

## Login e sessão

| Variável | Função | Serviço | Obrigatória | Dono | Origem |
|---|---|---|---|---|---|
| `ATHENA_JWT_CHAVE_PUBLICA` | Confere a sessão | api | Sim | Backend | Par RS256 gerado pelo Backend |
| `ATHENA_JWT_CHAVE_PRIVADA` | Assina a sessão | api | Sim | Backend | Par RS256 gerado pelo Backend |
| `ATHENA_GOOGLE_CLIENT_ID` | Login com Google | api | Sim | Backend | Google Cloud, cliente da Athena V2 |
| `ATHENA_GOOGLE_CLIENT_SECRET` | Login com Google | api | Sim | Backend | Google Cloud, cliente da Athena V2 |
| `ATHENA_URL_PUBLICA` | Endereço da Athena | api | Sim | Backend | DNS |
| `ATHENA_ORIGENS_PERMITIDAS` | Sites que chamam a API; no local, vazio usa `ATHENA_URL_PUBLICA` | api | Sim | Backend | Dokploy |
| `ATHENA_DOMINIOS_PERMITIDOS` | Domínios de e-mail que entram | api | Padrão GEX | Backend | Dokploy |
| `ATHENA_ADMINS` | E-mails com papel de admin, separados por vírgula; recebem os alertas da rotina quando `ATHENA_ALERTA_EMAILS` está vazia | api | Sim | Backend | Dokploy |
| `ATHENA_ALERTA_EMAILS` | E-mails que recebem os alertas da rotina, separados por vírgula, só fora do ambiente `local`; vazia usa `ATHENA_ADMINS`; o botão de teste do painel não usa esta lista: envia só a falha de teste, só para o admin que clicou, em qualquer ambiente | api | Não | Backend | Dokploy |
| `ATHENA_SESSAO_DIAS` | Duração da sessão | api | Padrão 30 | Backend | Código |
| `ATHENA_SMTP_HOST` | Servidor do Magic Link e dos alertas por e-mail | api | Padrão GEX | Backend | WHM |
| `ATHENA_SMTP_PORTA` | 587 em produção | api | Padrão 465 | Backend | WHM |
| `ATHENA_SMTP_USUARIO` | Conta de envio | api | Sim | Backend | WHM |
| `ATHENA_SMTP_SENHA` | Senha da conta de envio | api | Sim | Backend | WHM |
| `ATHENA_MAGIC_LINK_MINUTOS` | Validade do link | api | Padrão 15 | Backend | Código |
| `ATHENA_MAGIC_LINK_LIMITE` | Pedidos por 15 minutos | api | Padrão 3 | Backend | Código |

## Integrações

| Variável | Função | Serviço | Obrigatória | Dono | Origem |
|---|---|---|---|---|---|
| `ATHENA_CHATWOOT_API_URL` | Endereço do Chatwoot | api, worker | Sim | Backend | Chatwoot |
| `ATHENA_CHATWOOT_CONTA` | Número da conta; a conta 2 é recusada | api, worker | Sim | Backend | Chatwoot |
| `ATHENA_CHATWOOT_API_TOKEN` | Acesso do usuário do agente, com papel de agente; sem ele, o worker fica parado | api, worker | Para ler e atender mensagens | Backend | Perfil do usuário no Chatwoot |
| `ATHENA_CHATWOOT_WEBHOOK_SECRET` | Confere a assinatura do webhook; vazio recusa toda entrega | api | Para receber mensagens | Backend | Gerado pelo Chatwoot |
| `ATHENA_WEBHOOK_TOKEN_INTERNO` | Token que um sistema interno envia em `Authorization: Bearer` para avisar de uma mensagem em `/v1/webhooks/chatwoot`, no lugar da assinatura; 32 caracteres ou mais, sem contar espaços nas pontas, senão o serviço recusa subir (inclusive quando só tem espaços); vazio recusa todo pedido com esse cabeçalho | api | Não | Backend | Gerado pelo Backend |
| `ATHENA_DEBOUNCE_SEGUNDOS` | Espera, de 0 a 60 segundos, antes de o worker pegar uma mensagem; as mensagens da mesma conversa que chegam nesse intervalo são atendidas juntas, uma vez, pela última, depois que todas cumprem a espera (a primeira aguarda no máximo o dobro do intervalo); as anteriores ficam como `agrupada`, sem gastar IA, e o desfecho delas é o da mensagem que as atendeu; mensagem em espera de nova tentativa não entra no grupo; em `0`, cada mensagem é atendida sozinha | worker | Padrão 10 | Backend | Código |
| `ATHENA_CHATWOOT_CAIXAS` | Caixas que as ferramentas podem ler, separadas por vírgula; vazia não libera nenhuma; o serviço recusa subir se uma caixa de `ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO` não estiver nela | api, worker | Para receber e atender mensagens | Backend | Dokploy |
| `ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO` | Caixas que o webhook aceita, o worker atende e a escrita alcança; vazia não libera nenhuma e deixa o worker parado, e todas precisam estar em `ATHENA_CHATWOOT_CAIXAS` | api, worker | Para receber e atender mensagens | Backend | Dokploy |
| `ATHENA_CHATWOOT_ESCRITA` | Liga a escrita do worker no Chatwoot: atributos `ia_*` a cada classificação (uma por conversa, e de novo quando uma pessoa troca o time), a etiqueta principal `athena-ai` em toda conversa classificada, a etiqueta de canal (`sms` ou `email`), a etiqueta `ia-fraude` em compra não reconhecida, a etiqueta `duplicado` com nota na conversa duplicada, `ia_prioridade` `P0` com nota no contato em rajada, o time da célula conforme `ATHENA_CHATWOOT_TIMES` e nota privada na primeira leitura da conversa e, depois, só quando muda o motivo (confirmado ou provável), a célula ou a confiança, ou quando a prioridade sobe; tudo só nas caixas de atendimento; em `false`, o fluxo roda, gasta IA e termina sem nota; só o dono liga | worker | Padrão `false` | Backend | Dokploy |
| `ATHENA_CHATWOOT_RESOLVER_DUPLICADO` | Em `true`, o worker resolve a conversa duplicada depois de gravar a etiqueta `duplicado` e a nota com o link da original; em `false`, a rota de status fica fora das rotas permitidas e a conversa segue aberta; depende de `ATHENA_CHATWOOT_ESCRITA`; só o dono liga | worker | Padrão `false` | Backend | Dokploy |
| `ATHENA_CHATWOOT_TIMES` | Time de cada célula, no formato `sac=N,retencao=N,bko=N`; o passo de decisão atribui o time da célula com o motivo na faixa alta ou com a célula gravada acima do SAC, e o do SAC na dúvida, só em conversa que ainda não tem time e, em conversa de SMS, só quando a célula é Retenção; time que outra pessoa ou automação pôs ou tirou fica como está; a nota privada diz o time atribuído ou por que não houve atribuição; célula sem time na lista, ou com time que o Chatwoot não tem, fica sem atribuição, e os atributos e a nota saem assim mesmo | worker | Para atribuir time | Backend | Dokploy |
| `ATHENA_CHATWOOT_CAIXAS_SMS` | Caixas de SMS, separadas por vírgula; conversa de uma delas tem canal SMS mesmo quando a caixa é do tipo API e o contato tem e-mail: recebe a etiqueta `sms`, nunca `email`, e só recebe time quando a célula é Retenção, lida pelo Jev na faixa alta, e em conversa ainda sem time; fora da lista, vale o tipo da caixa, e a caixa do tipo API só é SMS quando o contato tem telefone e não tem e-mail; a etiqueta de canal (`sms` ou `email`) sai com `ATHENA_CHATWOOT_ESCRITA` ligada | api, worker | Não | Backend | Dokploy |
| `ATHENA_CHATWOOT_ETIQUETAS_48H` | Etiquetas que marcam conversa da célula 48H, separadas por vírgula; `time-48h`, `time-48h-sodaslim`, `time-48h-sodatide` e `time-48h-gumitide` valem sempre, mesmo fora da lista, e a variável só acrescenta outras; conversa com uma delas, com o atributo `celula_48h_codigo` preenchido ou com um código da 48H no assunto do e-mail ou no texto de uma mensagem pública, da atendida para trás (`RCV48H`, `SSLM48H`, `SDT48H`, `GMT48H`), para na guarda, sem gastar IA, e a escrita recusa a conversa; nota privada sozinha não marca a célula | worker | Não; as 4 etiquetas da 48H da conta já valem sem ela | Backend | Dokploy |
| `ATHENA_OPENROUTER_API_KEY` | Modelos de IA, com ZDR exigido por requisição; fora do ambiente `local`, a API também consulta o consumo da chave no dia, na subida e a cada 5 minutos; api e worker usam a mesma chave, senão o custo do dia não bate; sem ela, o worker fica parado | api, worker | Sim | Backend | OpenRouter |
| `ATHENA_INTEGRATIONS_KEY` | Cifra credenciais no banco; 32 bytes em base64 | api, worker | Sim | Backend | Gerada pelo Backend |
| `ATHENA_PLANILHAS_CLIENT_ID` | Leitura das planilhas | api, worker | Sim | Backend | Google Cloud, cliente das planilhas |
| `ATHENA_PLANILHAS_CLIENT_SECRET` | Leitura das planilhas | api, worker | Sim | Backend | Google Cloud, cliente das planilhas |

## Lake

O container recebe um usuário do IAM só de leitura, pelas variáveis do Dokploy. A região é `us-east-1`, e o workgroup já impõe o bucket de saída.

O worker busca pedido, estorno, disputa e rastreio só na prata (`gex_db_prod_silver`). Sem a chave, o segredo ou o workgroup, ou se o cliente da AWS não puder ser criado, ele sobe do mesmo jeito: todo pedido sai como não consultado e o caso vai para uma pessoa. O comando de saúde também usa estas variáveis.

| Variável | Função | Serviço | Obrigatória | Dono | Origem |
|---|---|---|---|---|---|
| `AWS_REGION` | Região do lake | worker | Padrão `us-east-1` | Dados | AWS |
| `AWS_ACCESS_KEY_ID` | Usuário só de leitura | worker | Para consultar pedidos | Dados | AWS IAM |
| `AWS_SECRET_ACCESS_KEY` | Usuário só de leitura | worker | Para consultar pedidos | Dados | AWS IAM |
| `ATHENA_WORKGROUP` | Workgroup das consultas | worker | Para consultar pedidos | Dados | Amazon Athena |
| `ATHENA_OUTPUT` | Bucket dos resultados; dispensável, o workgroup impõe a saída | worker | Não | Dados | S3 |
| `ATHENA_LAKE_TETO_BYTES` | Teto de bytes lidos por consulta; passou, a consulta é cancelada; o workgroup corta em 10 GB | worker | Padrão 5 GiB | Backend | Código |

## O que ligar no Dokploy, em ordem

1. `athena-api` com as obrigatórias. As migrations rodam na subida dela.
2. `athena-worker` com a mesma imagem, o comando `python -m athena.worker`, `ATHENA_PAPEL=worker` e as obrigatórias do worker. Sem caixa de atendimento, ele fica parado.
3. Nos dois, `ATHENA_CHATWOOT_CAIXAS` e `ATHENA_CHATWOOT_CAIXAS_ATENDIMENTO` iguais, e `ATHENA_CHATWOOT_API_TOKEN` com papel de agente.
4. Só no worker, `ATHENA_CHATWOOT_ESCRITA`, quando o dono autorizar. O token precisa ser de um usuário membro só das caixas de atendimento.
5. Só na API, `ATHENA_CHATWOOT_WEBHOOK_SECRET`, por último. O webhook do Chatwoot assina `message_created` e `conversation_updated` e aponta para `/v1/webhooks/chatwoot`; sem o `conversation_updated`, a troca de time feita por uma pessoa não reclassifica a conversa. Com o webhook ligado e o worker parado, as mensagens esperam na fila.

As planilhas não são variáveis. No Google Cloud, a URL de retorno do cliente é `ATHENA_URL_PUBLICA` mais `/v1/integracoes/planilhas/callback`. As APIs do Google Sheets e do Google Drive ficam ativadas no projeto. Um admin abre `/v1/integracoes/planilhas/iniciar` para autorizar a leitura das planilhas e do Drive e envia os IDs em `PUT /v1/integracoes/planilhas`. Sem isso, nenhuma planilha é lida.

O modelo do redator não é variável: fica em `athena.configuracao`, na chave `redator`, criada pela migration. Com `ligado` em `false`, a nota sai sem texto sugerido.
