# Steam Deals Bot

Monitor de promoções da **Steam Brasil**, com dashboard web e publicação automática no Discord. A aplicação coleta ofertas de forma centralizada, mantém snapshots no banco de dados e distribui promoções para os servidores que ativaram o serviço.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## Funcionalidades

- **Dashboard público:** ofertas com desconto, promoções gratuitas e calendário de grandes promoções sazonais.
- **Busca e filtros:** pesquisa por nome, tipo de jogo e faixa de preço; ordenação por desconto, preço ou observação mais recente.
- **Classificação de jogos:** utiliza marcadores populares da Steam e, como alternativa, gêneros oficiais disponíveis nos metadados.
- **Discord por servidor:** cada servidor configura seu canal e pode iniciar, pausar ou retomar as publicações.
- **Fila persistente:** mensagens são registradas antes do envio, com deduplicação, retentativas e dead-letter.
- **Monitoramento operacional:** páginas administrativas para saúde do sistema, eventos e alertas.
- **Coleta resiliente:** preserva o último snapshot válido quando uma varredura não atinge os critérios de sucesso.

## Prévia do projeto

### Dashboard
![Prévia do dashboard Steam Deals](docs/images/dashboard-preview.svg)

### Publicação no Discord
![Exemplo de publicação do Steam Deals Bot no Discord](docs/images/discord-post-preview.svg)

> As imagens são prévias ilustrativas. Nomes, preços e horários exibidos nelas são fictícios; a aplicação real utiliza dados coletados da Steam Brasil.

## Como funciona

1. O scanner consulta fontes públicas da Steam Store e reúne os jogos em promoção.
2. Catálogo, observações e snapshots são persistidos no banco de dados.
3. O dashboard apresenta os snapshots atuais e as informações sazonais cadastradas.
4. Promoções elegíveis são enfileiradas para cada servidor Discord ativo.
5. O entregador processa a fila e registra o resultado das tentativas.

A coleta é centralizada: pausar as publicações de um servidor **não** interrompe o scanner nem afeta os demais servidores.

## Dashboard

A página inicial (/) é pública e não exige login.

### Calendário de grandes promoções
- Destaca uma promoção sazonal em andamento, quando houver.
- Na ausência de promoção ativa, apresenta a próxima com data oficial cadastrada.
- Mostra datas de início e fim e a contagem regressiva.
- Não estima datas que ainda não foram anunciadas oficialmente.

### Ofertas com desconto
- Exibe nome, imagem, AppID, desconto, preço atual, preço original e horário da observação.
- Permite buscar pelo nome do jogo.
- Permite filtrar por tipo de jogo e por preço mínimo/máximo.
- Permite ordenar por maior desconto, menor preço ou observação mais recente.
- Possui paginação e atualiza os dados automaticamente a cada 60 segundos.

### Promoções gratuitas por tempo limitado
- **Grátis para sempre (Free to Keep):** oferta temporária que concede uma licença permanente quando resgatada dentro do prazo.
- **Fim de semana grátis (Free Weekend):** acesso temporário; não equivale a receber uma licença permanente.
- Exibe o preço normal quando informado pela loja e o horário da última observação.
- Possui busca, filtro por tipo de jogo e paginação.

### Classificação por tipo de jogo
A classificação é feita localmente, a partir dos metadados armazenados:
1. O sistema tenta classificar pelo conjunto de marcadores populares da comunidade Steam.
2. Quando não encontra um marcador reconhecido, utiliza os gêneros oficiais disponíveis.
3. Se nenhuma regra corresponder, o jogo aparece como **Outros / Não classificados**.

A classificação não depende de consulta ao IsThereAnyDeal. A integração ITAD não faz parte da versão atual da branch main.

### Snapshots e histórico de preços
As ofertas com desconto e as promoções gratuitas são mantidas em snapshots independentes. Um snapshot só é substituído quando sua coleta termina com sucesso; falhas parciais preservam a última lista válida.

O sistema mantém o menor preço observado por jogo como agregado persistente. As observações detalhadas de ofertas e preços são limpas periodicamente; portanto, não existe necessariamente uma série temporal completa desde a instalação. Os dados não representam o histórico completo da Steam nem garantem o menor preço histórico absoluto.

## Bot Discord

Depois de convidar o bot, uma pessoa com a permissão **Gerenciar servidor** escolhe o canal e controla as publicações:

| Comando | Permissão | Ação |
|---|---|---|
| /iniciar canal:#promocoes | Gerenciar servidor | Ativa as publicações e define ou atualiza o canal. |
| /pausar | Gerenciar servidor | Pausa as publicações automáticas naquele servidor. |
| /retomar | Gerenciar servidor | Reativa as publicações no canal já configurado. |

**Importante:** /pausar não apaga nem cancela os itens pendentes. Eles permanecem na fila e deixam de ser elegíveis para envio enquanto o servidor estiver pausado. Ao executar /retomar, os itens pendentes voltam a poder ser processados.

O canal fica salvo no banco de dados. Não é necessário executar /iniciar novamente apenas para retomar o serviço.

### Conteúdo das publicações
As mensagens são enviadas em embeds e podem incluir:
- Nome do jogo e link para a página na Steam.
- Percentual de desconto e preços em reais.
- Imagem do jogo, quando disponível.
- Categorias e marcadores populares, quando disponíveis.
- Indicação de menor preço observado pelo bot, quando aplicável.

As ofertas Free to Keep e Free Weekend recebem mensagens próprias, com a modalidade, preço normal quando informado e data de término quando disponível. A deduplicação é independente por servidor.

### Permissões e convite
Use os escopos OAuth2:
- bot
- applications.commands

No canal escolhido, o bot precisa de:
- **Visualizar canal** (View Channel).
- **Enviar mensagens** (Send Messages).
- **Incorporar links** (Embed Links).

As confirmações dos comandos são respostas privadas (ephemeral). Apenas membros com **Gerenciar servidor** podem controlar o serviço.

## Coleta da Steam

Valores padrão:

| Configuração | Padrão | Descrição |
|---|---:|---|
| SCAN_INTERVAL_SECONDS | 900 | Intervalo entre ciclos (15 minutos). |
| MAX_SCAN_PAGES | 10 | Limite de páginas por fonte paginada. |
| PAGE_SIZE | 50 | Itens por página. |
| REQUEST_DELAY_SECONDS | 1.2 | Pausa entre páginas. |
| STEAM_COUNTRY | br | Região da loja. |
| STEAM_LANGUAGE | brazilian | Idioma da loja. |

O scanner consulta o hub público de Ofertas especiais da Steam, percorre os blocos paginados do content hub e complementa os resultados com buscas públicas em diferentes ordenações e a vitrine de destaques. Os resultados são consolidados por AppID.

A coleta de promoções gratuitas utiliza buscas públicas da Steam Store e metadados dos pacotes. O scanner limita a quantidade de candidatos gratuitos processados por ciclo e só classifica uma oferta quando encontra indicadores explícitos nos dados retornados.

A Steam não oferece uma API pública que garanta a enumeração de 100% dos descontos ou de todas as promoções gratuitas ativas. A cobertura depende das informações públicas disponibilizadas pela loja; o projeto não deve ser interpretado como catálogo oficial e exaustivo.

O crawler tolera falhas isoladas, registra varreduras incompletas e preserva o último snapshot confiável quando a cobertura fica abaixo do mínimo esperado. Reduzir excessivamente o intervalo ou aumentar muito a paginação pode provocar limitação de requisições ou instabilidade no acesso à Steam.

### SteamDB
A SteamDB é uma referência visual e funcional, não uma fonte automatizada deste projeto. O bot consulta diretamente a Steam e não extrai páginas da SteamDB. Consulte o [FAQ da SteamDB](https://steamdb.info/faq/) e a documentação oficial de [Free to Keep](https://partner.steamgames.com/doc/marketing/discounts/freetokeep).

## Painel administrativo e monitoramento

As páginas administrativas exigem autenticação:
- /login: autenticação do painel.
- /health: estado do scanner, Discord, PostgreSQL, duração dos ciclos e conectividade.
- /operations: eventos operacionais recentes, com filtros por origem e severidade.
- /admin-alerts: alertas ativos e resolvidos, leitura dos alertas e configuração dos limites de detecção.

O monitor operacional acompanha a disponibilidade do banco, atrasos do scanner, erros consecutivos e conexão do Discord. Os limites de detecção podem ser ajustados na página de alertas.

O endpoint público /healthz é usado pelo Railway para readiness e verifica a conectividade com o banco. Ele não expõe detalhes internos do painel.

## Arquitetura

- **Python:** aplicação e rotinas assíncronas.
- **FastAPI:** dashboard, autenticação e endpoints.
- **discord.py:** integração e comandos slash.
- **SQLAlchemy async:** persistência e consultas.
- **PostgreSQL:** banco recomendado para produção e compartilhamento do estado entre réplicas.
- **Discord Outbox:** fila durável, deduplicação, agendamento e histórico de tentativas.
- **Docker + Railway:** empacotamento e execução em nuvem.

O scanner utiliza um advisory lock do PostgreSQL para impedir que duas instâncias executem simultaneamente o mesmo ciclo. Tarefas de segundo plano são supervisionadas e reiniciadas após encerramentos inesperados.

### Principais tabelas

| Tabela | Responsabilidade |
|---|---|
| games | Catálogo, categorias, gêneros, marcadores e menor preço observado. |
| offers | Observações de ofertas e descontos. |
| price_history | Observações de preços ao longo do tempo. |
| current_promotions | Snapshot das promoções com desconto atualmente encontradas. |
| current_free_promotions | Snapshot separado de Free to Keep e Free Weekend. |
| guild_configs | Canal e estado de publicação de cada servidor Discord. |
| guild_notifications | Deduplicação das notificações por servidor e jogo/oferta. |
| discord_outbox | Mensagens persistidas antes do envio. |
| discord_outbox_state | Agendamento de retentativas e estado de dead-letter. |
| discord_outbox_attempts | Resultado, duração e classe de erro de cada tentativa. |
| operational_events | Registro sanitizado de eventos operacionais. |
| operational_alert_config | Limites configuráveis dos alertas operacionais. |
| operational_alerts | Alertas ativos e resolvidos. |
| operational_alert_reads | Estado de leitura dos alertas. |
| maintenance_state | Estado persistente de rotinas de manutenção. |
| dashboard_login_attempts | Tentativas de login usadas na limitação de acesso. |

As tabelas são inicializadas pela aplicação. Atualizações não devem apagar o PostgreSQL existente nem executar remoções manuais sem uma migração planejada.

### Entrega e garantias da fila
As mensagens são gravadas na Outbox antes de qualquer chamada ao Discord. O sistema deduplica publicações por servidor, aplica backoff exponencial limitado e tenta novamente falhas transitórias. Erros permanentes ou itens que atingem o limite de tentativas são marcados como dead-letter.

O Discord não oferece uma chave de idempotência para envio. Se houver falha de conexão exatamente depois de o Discord aceitar a mensagem e antes de a aplicação registrar a confirmação, uma duplicata ainda é possível.

## Deploy no Railway

1. Conecte o serviço web ao repositório e à branch main.
2. Adicione um serviço PostgreSQL ao projeto Railway.
3. Configure DATABASE_URL com a URL fornecida pelo PostgreSQL.
4. Configure as variáveis de ambiente necessárias.
5. Gere um domínio público e inclua-o em ALLOWED_HOSTS.
6. Configure o health check para /healthz.

Se DISCORD_TOKEN não estiver configurado, o dashboard e o scanner podem iniciar normalmente, mas o bot Discord permanecerá desligado.

### Variáveis de ambiente

As variáveis abaixo correspondem às configurações reconhecidas pela aplicação e ao arquivo .env.example.

| Variável | Finalidade | Padrão / exemplo |
|---|---|---|
| DISCORD_TOKEN | Token do bot Discord. | Vazio (bot desligado). |
| DATABASE_URL | URL de conexão do banco. | PostgreSQL no Railway; SQLite local para desenvolvimento. |
| DASHBOARD_USERNAME | Usuário administrativo. | admin |
| DASHBOARD_PASSWORD | Senha administrativa. | Deve ser definida; não use senha padrão. |
| SESSION_SECRET | Segredo de assinatura das sessões. | Gerado automaticamente; defina um segredo exclusivo com pelo menos 32 caracteres em produção. |
| COOKIE_SECURE | Exige cookie seguro em HTTPS. | true |
| ALLOWED_HOSTS | Hosts permitidos, separados por vírgula. | Domínio Railway, localhost, 127.0.0.1. |
| STEAM_COUNTRY | Região da loja Steam. | br |
| STEAM_LANGUAGE | Idioma dos dados da loja. | brazilian |
| SCAN_INTERVAL_SECONDS | Intervalo entre ciclos de coleta. | 900 |
| MAX_SCAN_PAGES | Limite de páginas consultadas. | 10 |
| PAGE_SIZE | Itens por página. | 50 |
| REQUEST_DELAY_SECONDS | Pausa entre páginas. | 1.2 |
| HTTP_TIMEOUT_SECONDS | Timeout das requisições HTTP. | 25 |
| APPDETAILS_REQUESTS_PER_WINDOW | Limite de consultas AppDetails por janela. | 120 |
| APPDETAILS_WINDOW_SECONDS | Duração da janela AppDetails. | 300 |
| APPDETAILS_MIN_INTERVAL_SECONDS | Intervalo mínimo entre consultas AppDetails. | 2.0 |
| APPDETAILS_CYCLE_TIMEOUT_SECONDS | Tempo máximo do ciclo AppDetails. | 480 |
| APPDETAILS_MAX_RETRIES | Número máximo de retentativas AppDetails. | 2 |
| APPDETAILS_BATCH_PRICES_ENABLED | Habilita consulta em lote de preços. | false |
| APPDETAILS_BATCH_SIZE | Tamanho máximo do lote de preços. | 5 |
| HISTORICAL_LOW_ALERTS | Habilita sinalização de menor preço observado. | true |
| LOG_LEVEL | Nível de log da aplicação. | INFO |

Não compartilhe tokens, senhas ou valores reais de SESSION_SECRET. O arquivo .env.example contém apenas valores de exemplo e deve ser copiado para .env no ambiente local.

## Segurança

- Defina uma senha administrativa forte e exclusiva.
- Configure um SESSION_SECRET aleatório e exclusivo para produção.
- Mantenha COOKIE_SECURE=true em produção com HTTPS.
- O login limita tentativas por IP e persiste esse controle no banco, compartilhando-o entre réplicas.
- Hosts HTTP são validados por allowlist; atualize ALLOWED_HOSTS ao usar domínio personalizado.
- A aplicação aplica cabeçalhos de segurança e mantém a documentação OpenAPI desativada.
- Requisições que alteram estado validam a origem (Origin/Referer).
- Nunca envie tokens, senhas ou arquivos .env para o GitHub.

## Desenvolvimento local

1. Clone o repositório.
2. Copie .env.example para .env.
3. Configure PostgreSQL ou mantenha SQLite para desenvolvimento local.
4. Preencha as credenciais necessárias. Para usar o bot localmente, configure DISCORD_TOKEN.
5. Inicie a aplicação:

~~~bash
docker compose up --build
~~~

6. Acesse http://localhost:8000.

## Escopo atual

A experiência ativa concentra-se no dashboard público de ofertas, na coleta centralizada e na publicação automática por servidor Discord. Cadastro manual de jogos, favoritos, watchlists, alertas individuais de preço, preferências de variação e diagnósticos manuais de permissões não fazem parte do produto atual e tiveram seus caminhos de execução removidos.

A limpeza do código não executa DROP TABLE. Tabelas legadas que já existam no PostgreSQL permanecem intactas, mas deixam de ser mapeadas ou utilizadas pela aplicação.

A integração com IsThereAnyDeal está fora da branch main até que sua implementação seja revisada e incorporada separadamente.

## CI

O GitHub Actions executa as seguintes verificações:
- **Python checks:** instalação e validação das dependências, auditoria com pip-audit, compilação com compileall e testes automatizados com pytest.
- **Steam Specials live smoke test:** consulta real às ofertas da Steam e validação dos cards retornados.

Workflows: [Python checks](https://github.com/Vagodev/steam-deals-bot/actions/workflows/ci.yml) · [Steam Specials live smoke test](https://github.com/Vagodev/steam-deals-bot/actions/workflows/steam-live-smoke.yml).

## Licença

Este projeto está licenciado sob a **MIT License**. Consulte [LICENSE](LICENSE) para ver o texto completo.
