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

`POST /v1/webhooks/chatwoot` confere a assinatura e guarda os ids na fila. O worker lê a conversa no Chatwoot e roda o fluxo: guarda, classificar e buscar o pedido em paralelo, célula e risco, conhecimento, oferta, redigir, checar e decidir. O resultado é no máximo uma nota privada por mensagem; nada vai ao cliente. A primeira leitura da conversa gera nota. Depois, só há nota nova quando muda o motivo (o confirmado ou, sem confiança alta, o provável), a célula ou a confiança, ou quando a prioridade sobe, e a nota diz o que mudou; nos outros casos o worker atualiza só os atributos `ia_*` e a passada termina como `sem_mudanca`, em evento `passo`. A comparação usa a última leitura que a Athena terminou de gravar, guardada em `athena.chatwoot_gravacoes`. Mensagem repetida, em rajada ou acima do teto de custo para na guarda, sem nota. `athena/agentes/ligacoes.py` liga cada passo à ferramenta real.

- **Escrita desligada** (`ATHENA_CHATWOOT_ESCRITA=false`, o padrão): o fluxo roda e termina sem nota.
- **Célula 48H:** a conversa com um código da 48H no assunto do e-mail ou no texto de uma mensagem pública, da atendida para trás (`RCV48H`, `SSLM48H`, `SDT48H`, `GMT48H`), com o atributo `celula_48h_codigo` preenchido ou com uma etiqueta de `ATHENA_CHATWOOT_ETIQUETAS_48H` para na guarda, antes de gastar IA e sem nenhuma escrita. O desfecho fica na trilha como `devolvida_humano`, com o motivo `celula_48h`.
- **Célula:** a regra segue a ordem 48H, BackOffice, Retenção e SAC. BackOffice é o acompanhamento de reembolso de quem já devolveu (submotivos `informa_devolucao`, `reembolso_nao_recebido` e `reembolso_menor`) e o acompanhamento sem submotivo lido; Retenção são os motivos de quem pediu cancelamento ou reembolso e o acompanhamento com outro submotivo; o resto fica no SAC. Motivo lido fora da faixa `alta` vai para o SAC. Submotivo lido fora da faixa `alta` conta como sem submotivo: no acompanhamento de reembolso, a célula é BackOffice. O acompanhamento de reembolso não recebe oferta de retenção, em nenhuma célula.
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

O fluxo ainda não consulta a base: `buscar_conhecimento` segue na busca por palavras.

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
