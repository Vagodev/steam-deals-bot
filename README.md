# Steam Deals Bot

Monitor de promoções da **Steam Brasil** com publicação automática no Discord. O projeto foi simplificado para ter apenas duas experiências: um painel público de observação (com login administrativo) e um bot Discord controlado por três comandos.

- **Dashboard:** mostra a próxima grande promoção sazonal e os jogos que o coletor encontrou em promoção.
- **Discord:** publica automaticamente as ofertas encontradas nos servidores que ativaram o serviço.
- **Sem cadastro manual:** ninguém precisa adicionar AppIDs, escolher jogos, criar favoritos ou configurar alertas para receber as promoções.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## Prévia do projeto

### Dashboard público

![Prévia do dashboard Steam Deals](docs/images/dashboard-preview.svg)

### Publicação do bot no Discord

![Exemplo de publicação do Steam Deals Bot no Discord](docs/images/discord-post-preview.svg)

> As imagens acima são prévias ilustrativas do layout. Os nomes dos jogos, preços e horários são fictícios; a aplicação real exibe os dados coletados da Steam Brasil.

## Visão geral

1. O serviço consulta automaticamente as ofertas públicas da Steam Brasil.
2. Os resultados são armazenados no PostgreSQL.
3. O dashboard apresenta a promoção sazonal em destaque e a lista atual de jogos em oferta.
4. Cada servidor Discord escolhe um canal e liga, pausa ou retoma suas próprias publicações.
5. A fila persistente de mensagens permite tentar novamente entregas que falharam temporariamente.

A coleta é centralizada: pausar as mensagens de um servidor **não** interrompe o monitoramento da Steam nem afeta os outros servidores. Quando `ITAD_API_KEY` está configurada, o catálogo também consulta o IsThereAnyDeal pelo Steam AppID e combina as tags retornadas com as tags Steam/SteamSpy para melhorar a classificação e os filtros. A consulta é armazenada por jogo por até 30 dias; falhas são tentadas novamente após um dia.

## Dashboard

Acesse o domínio web configurado no Railway e entre com o usuário e a senha administrativos.

A página inicial concentra as informações essenciais:

### Grande promoção Steam
- Exibe uma promoção sazonal em andamento, quando houver.
- Caso não exista uma promoção sazonal ativa, mostra a próxima com data oficial cadastrada.
- Apresenta datas de início e fim e a contagem de dias até começar.
- Datas ainda não anunciadas oficialmente não são estimadas.

### Jogos em promoção
- Lista automaticamente as ofertas atuais encontradas pelo coletor.
- Mostra imagem, nome, AppID, percentual de desconto, preço promocional, preço original e horário da observação.
- Permite pesquisar pelo nome do jogo.
- Permite ordenar por maior desconto, menor preço ou observação mais recente.
- Atualiza os dados automaticamente a cada 60 segundos.

A lista de ofertas atuais é mantida separada do histórico de preços. O snapshot do dashboard só é substituído quando as duas fontes de coleta terminam com sucesso; uma falha parcial não apaga a última lista válida.

O sistema conserva o menor preço observado por jogo como agregado persistente. As observações detalhadas de ofertas e preços são limpas diariamente; portanto, não há uma série temporal completa desde a instalação. Nenhum desses dados representa o histórico completo da Steam nem garante o menor preço histórico absoluto.

## Bot Discord

O bot foi projetado para funcionar sem configuração complexa. Depois de convidá-lo para o servidor, um administrador escolhe o canal de publicação e controla o serviço com três comandos.

| Comando | Quem pode usar | O que faz |
|---|---|---|
| `/iniciar canal:#promocoes` | Usuário com **Gerenciar servidor** | Ativa as publicações naquele servidor e define o canal de destino. |
| `/pausar` | Usuário com **Gerenciar servidor** | Interrompe as publicações naquele servidor. Mensagens de promoção ainda pendentes na fila são canceladas. |
| `/retomar` | Usuário com **Gerenciar servidor** | Reativa as publicações no canal que já estava configurado. |

### O que aparece nas mensagens

Cada promoção é publicada em um embed com:
- Nome do jogo e link direto para a página na Steam.
- Percentual de desconto.
- Preço promocional em reais.
- Preço original em reais.
- Imagem do jogo, quando disponibilizada pela Steam.
- Identificação de que a oferta é da Steam Brasil.

O bot publica as ofertas encontradas automaticamente, sem exigir que alguém cadastre jogos ou AppIDs. A deduplicação é independente por servidor, para que a configuração de um servidor não impeça a publicação em outro.

### Configuração necessária no Discord

Convide o aplicativo usando os escopos:
- `bot`
- `applications.commands`

No canal escolhido, o bot precisa destas permissões:
- **Visualizar canal** (View Channel).
- **Enviar mensagens** (Send Messages).
- **Incorporar links** (Embed Links).

Somente pessoas com a permissão **Gerenciar servidor** podem iniciar, pausar ou retomar o serviço. As respostas de confirmação dos comandos são privadas (ephemeral).

### Exemplo de uso

1. No servidor, execute `/iniciar`.
2. Selecione o canal `#promocoes`.
3. O bot começa a publicar as novas ofertas encontradas nos ciclos de coleta.
4. Para interromper temporariamente, execute `/pausar`.
5. Para voltar a receber, execute `/retomar`.

O canal escolhido fica salvo no banco de dados. Não é necessário executar `/iniciar` novamente apenas para retomar as mensagens. Itens que já estavam na fila permanecem aguardando durante a pausa e voltam a ser elegíveis quando o serviço é retomado.

## Coleta de promoções

Configuração padrão:
- Intervalo entre ciclos: `SCAN_INTERVAL_SECONDS=900` (15 minutos).
- Máximo de páginas consultadas: `MAX_SCAN_PAGES=10`.
- Itens por página: `PAGE_SIZE=50`.
- Intervalo entre páginas: `REQUEST_DELAY_SECONDS=1.2` segundos.
- Região da loja: `STEAM_COUNTRY=br`.
- Idioma: `STEAM_LANGUAGE=brazilian`.

O coletor consulta diretamente o hub de Ofertas especiais da Steam (`/specials/`), percorrendo os blocos paginados do content hub `specials/TopSellers/render` e extraindo AppIDs, nomes, preços e descontos dos cards retornados. Essa leitura é complementada pela busca pública de promoções em cinco ordenações independentes — relevância padrão, menor preço, maior preço, avaliações e lançamentos recentes — e pela vitrine de destaques. Os resultados são consolidados por AppID. A paginação do hub respeita `MAX_SCAN_PAGES`, `PAGE_SIZE` e `REQUEST_DELAY_SECONDS`; se o hub falhar, a busca complementar continua disponível. A Steam não oferece uma API pública que garanta a enumeração de 100% de todos os descontos ativos; portanto, a cobertura depende dos dados públicos disponibilizados pela loja. O bot não deve ser interpretado como uma listagem oficial e exaustiva de todo o catálogo.

O intervalo de 15 minutos é o padrão. Cada ciclo pode fazer até 75 consultas paginadas (5 ordenações × 15 páginas), com pausa de 1,2 segundo entre páginas. O crawler tolera falhas isoladas, registra varreduras incompletas e preserva o último snapshot confiável quando a cobertura fica abaixo do mínimo. Reduzir o intervalo ou aumentar excessivamente as páginas pode causar limitação de requisições ou instabilidade no acesso à Steam.

### Jogos grátis por tempo limitado

Além dos descontos, o scanner consulta a busca pública da Steam Store para identificar ofertas temporariamente gratuitas. Os resultados são separados do snapshot de descontos e exibidos em uma seção própria do dashboard:

- **Grátis para sempre (Free to Keep):** promoção temporária que concede uma licença permanente quando resgatada durante o período.
- **Fim de semana grátis (Free Weekend):** acesso temporário para jogar; não equivale a receber o jogo permanentemente.
- O dashboard mostra o preço normal quando a loja o informa e o horário da última observação.
- O Discord publica embeds próprios para essas ofertas, com deduplicação por servidor e respeito aos comandos `/iniciar`, `/pausar` e `/retomar`.

A detecção usa endpoints públicos da própria Steam Store e os metadados dos pacotes. O scanner consulta até 60 candidatos gratuitos por ciclo para limitar o volume de requisições. Só classifica uma oferta quando encontra indicadores explícitos nos dados retornados. A Steam não oferece um endpoint público documentado que garanta encontrar todas as promoções gratuitas; portanto, a lista pode não ser exaustiva e o horário de término pode não estar disponível.

**SteamDB:** é usada como referência visual e funcional, não como fonte automatizada. A SteamDB informa que não oferece API pública geral e não permite scraping/crawling automatizado. O bot não extrai páginas da SteamDB; consulta diretamente a Steam. Veja o [FAQ da SteamDB](https://steamdb.info/faq/) e a documentação oficial de [Free to Keep](https://partner.steamgames.com/doc/marketing/discounts/freetokeep).

## Arquitetura e persistência

- **Python:** aplicação e rotinas assíncronas.
- **FastAPI:** dashboard e endpoints de saúde.
- **discord.py:** integração e comandos slash do Discord.
- **SQLAlchemy async + PostgreSQL:** catálogo, ofertas, snapshots atuais, histórico e estado por servidor.
- **Discord Outbox:** fila persistente, deduplicação e novas tentativas de entrega.
- **Docker + Railway:** execução em nuvem.

O scanner usa um advisory lock do PostgreSQL para evitar que duas instâncias executem simultaneamente o mesmo ciclo de coleta.

### Tabelas importantes

- `games`: catálogo dos jogos encontrados.
- `offers`: observações de ofertas.
- `current_promotions`: snapshot da lista de promoções atuais exibida no dashboard.
- `current_free_promotions`: snapshot independente de ofertas Free to Keep e Free Weekend.
- `price_history`: histórico de preços observado pelo serviço.
- `guild_configs`: canal e estado de publicação de cada servidor.
- `guild_notifications`: controle de duplicidade das publicações por servidor.
- `discord_outbox` e tabelas auxiliares: fila, agendamento e resultados das tentativas de envio.

As tabelas são criadas na inicialização. Não apague o PostgreSQL existente ao atualizar o projeto.

### Entrega de mensagens

As mensagens são persistidas antes do envio e processadas pela fila com retentativas e backoff. Erros permanentes ou excesso de tentativas podem levar um item à dead-letter. O Discord não oferece uma chave de idempotência para envio de mensagens; em uma falha de conexão exatamente após o Discord aceitar uma mensagem, mas antes da confirmação local, uma duplicata ainda é possível.

## Deploy no Railway

1. Conecte o serviço web à branch `main` deste repositório.
2. Adicione ou mantenha um serviço PostgreSQL no mesmo projeto.
3. Configure `DATABASE_URL` com a URL do PostgreSQL.
4. Configure as variáveis de ambiente abaixo.
5. Gere um domínio público para o serviço web.
6. O health check público do Railway usa `/healthz`.

### Variáveis de ambiente

| Variável | Finalidade |
|---|---|
| `DISCORD_TOKEN` | Token do bot Discord. |
| `DATABASE_URL` | Conexão com PostgreSQL. |
| `DASHBOARD_USERNAME` | Usuário do dashboard. |
| `DASHBOARD_PASSWORD` | Senha forte do dashboard; não existe senha padrão. |
| `SESSION_SECRET` | Segredo aleatório de sessão, com pelo menos 32 caracteres. |
| `COOKIE_SECURE` | Use `true` em produção com HTTPS. |
| `ALLOWED_HOSTS` | Hosts permitidos, separados por vírgula. Inclua o domínio público do Railway e qualquer domínio personalizado. |
| `SCAN_INTERVAL_SECONDS` | Intervalo de coleta; padrão 900. |
| `MAX_SCAN_PAGES` | Limite de páginas; padrão 10. |
| `PAGE_SIZE` | Itens por página; padrão 50. |
| `REQUEST_DELAY_SECONDS` | Pausa entre páginas; padrão 1.2. |
| `STEAM_COUNTRY` | Região da loja; padrão `br`. |
| `STEAM_LANGUAGE` | Idioma da loja; padrão `brazilian`. |
| `ITAD_API_KEY` | Chave opcional da API do IsThereAnyDeal; habilita enriquecimento de tags para jogos sem classificação. |

Se `DISCORD_TOKEN` não estiver configurado, o dashboard e o coletor podem iniciar, mas o bot Discord permanecerá desligado.

## Segurança

- Use uma senha administrativa forte.
- Gere um `SESSION_SECRET` aleatório e exclusivo para produção.
- Mantenha `COOKIE_SECURE=true` quando estiver usando HTTPS.
- O login possui limitação persistente de tentativas por IP, compartilhada entre réplicas por meio do PostgreSQL.
- Hosts HTTP são validados por allowlist; ajuste `ALLOWED_HOSTS` se usar domínio personalizado.
- Respostas incluem cabeçalhos de proteção e a documentação OpenAPI fica desativada na implantação.
- Hosts HTTP são validados por allowlist; ajuste `ALLOWED_HOSTS` se usar domínio personalizado.
- Respostas incluem cabeçalhos de proteção e a documentação OpenAPI fica desativada na implantação.
- Requisições que alteram estado validam a origem (Origin/Referer).
- Nunca envie tokens, senhas ou arquivos `.env` para o GitHub.

## Desenvolvimento local

1. Clone o repositório.
2. Copie `.env.example` para `.env`.
3. Preencha as variáveis necessárias e configure um PostgreSQL.
4. Execute:

```bash
docker compose up --build
```

5. Acesse `http://localhost:8000`.

## Escopo atual e itens fora da experiência simplificada

A interface ativa foi reduzida intencionalmente. O uso normal do produto não inclui cadastro de jogos, favoritos, watchlists, alertas individuais de preço, preferências de variação ou comandos administrativos complexos no Discord. Componentes e tabelas legados podem continuar no repositório e no banco por compatibilidade e preservação de dados, mas não fazem parte do fluxo simplificado exposto ao usuário.

## CI

O GitHub Actions executa:
- Compilação dos módulos Python com `compileall`.
- Testes automatizados com `pytest`.

Workflow: [Python checks](https://github.com/Vagodev/steam-deals-bot/actions/workflows/ci.yml).


## Licença

Este projeto está licenciado sob a **MIT License**. Consulte o arquivo [LICENSE](LICENSE) para ver o texto completo da licença.
