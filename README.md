# Steam Deals Bot

Aplicação simples para acompanhar promoções da Steam Brasil automaticamente, com um dashboard e publicação opcional no Discord.

## Como funciona

- O coletor consulta automaticamente as ofertas especiais e a vitrine de promoções da Steam.
- O dashboard mostra a próxima grande promoção sazonal com data oficial anunciada e a lista dos jogos em promoção encontrados.
- Não é necessário cadastrar jogos, criar favoritos ou configurar alertas.
- Cada servidor Discord pode iniciar, pausar e retomar o recebimento das mensagens.
- O PostgreSQL mantém o catálogo, as ofertas observadas e a fila de mensagens para que falhas temporárias de envio possam ser recuperadas.

A Steam não oferece um endpoint público que garanta a listagem de 100% de todos os descontos ativos. A cobertura depende dos dados disponibilizados pela loja e das páginas consultadas pelo coletor.

## Dashboard

Acesse o domínio da aplicação Railway e entre com as credenciais administrativas configuradas no ambiente.

A página principal contém:
- Próxima grande promoção sazonal ou promoção atualmente em andamento, com datas e contagem regressiva.
- Lista automática de todos os jogos em promoção encontrados pelo coletor.
- Busca por nome, ordenação por maior desconto, menor preço ou atualização mais recente.
- Atualização automática a cada 60 segundos.

Os preços são coletados para a região Brasil. A data de observação é exibida no horário de Brasília. O histórico começa a ser formado após a instalação do bot.

## Discord

Convide o bot para o servidor com os escopos `bot` e `applications.commands`. Permissões necessárias no canal: View Channel, Send Messages e Embed Links.

Os comandos disponíveis são:

| Comando | Função |
|---|---|
| `/iniciar canal:#promocoes` | Ativa o serviço e escolhe o canal que receberá todas as promoções encontradas. |
| `/pausar` | Pausa as mensagens automáticas naquele servidor. |
| `/retomar` | Retoma as mensagens automáticas naquele servidor. |

Somente usuários com a permissão **Gerenciar servidor** podem controlar o serviço. Cada servidor mantém seu próprio canal e estado de pausa. A coleta da Steam continua funcionando mesmo quando um servidor pausa as mensagens.

O bot publica automaticamente novas ofertas encontradas nos ciclos de coleta. Não é necessário cadastrar AppIDs, jogos ou filtros.

## Frequência e cobertura

- Intervalo padrão de coleta: `SCAN_INTERVAL_SECONDS=900` (15 minutos).
- Páginas consultadas: `MAX_SCAN_PAGES=10`.
- Itens por página: `PAGE_SIZE=50`.
- Pausa entre páginas: `REQUEST_DELAY_SECONDS=1.2`.
- Região: `STEAM_COUNTRY=br`.
- Idioma: `STEAM_LANGUAGE=brazilian`.

Aumentar agressivamente a frequência pode provocar bloqueios ou instabilidade no acesso à Steam. O coletor complementa a busca paginada com a vitrine de ofertas especiais, mas não promete cobertura integral do catálogo.

## Segurança

- Configure `DASHBOARD_USERNAME` e uma `DASHBOARD_PASSWORD` forte no Railway. Não há senha padrão.
- Configure `SESSION_SECRET` com pelo menos 32 caracteres aleatórios.
- Em produção com HTTPS, use `COOKIE_SECURE=true`.
- O login limita tentativas por IP e as requisições que alteram estado validam a origem.
- Nunca publique `.env`, token do Discord ou segredo de sessão.

## Railway

O projeto utiliza FastAPI, discord.py e PostgreSQL.

1. Configure o serviço da aplicação conectado à branch `main`.
2. Adicione um serviço PostgreSQL.
3. Configure `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
4. Configure `DISCORD_TOKEN`, `DASHBOARD_USERNAME`, `DASHBOARD_PASSWORD` e `SESSION_SECRET`.
5. Gere um domínio público para o serviço web.
6. O `railway.json` define o health check público em `/healthz`.

As tabelas são criadas automaticamente na inicialização. Não apague o PostgreSQL existente durante atualizações.

## Variáveis de ambiente

- `DISCORD_TOKEN`
- `DATABASE_URL`
- `DASHBOARD_USERNAME`
- `DASHBOARD_PASSWORD`
- `SESSION_SECRET`
- `COOKIE_SECURE=true`
- `SCAN_INTERVAL_SECONDS=900`
- `MAX_SCAN_PAGES=10`
- `PAGE_SIZE=50`
- `REQUEST_DELAY_SECONDS=1.2`
- `STEAM_COUNTRY=br`
- `STEAM_LANGUAGE=brazilian`

## Desenvolvimento local

1. Copie `.env.example` para `.env`.
2. Preencha as variáveis necessárias.
3. Execute `docker compose up --build`.
4. Abra `http://localhost:8000`.

## Limitações conhecidas

- O calendário exibe apenas promoções sazonais com datas anunciadas oficialmente no código; datas futuras ainda não confirmadas não são inventadas.
- O histórico de preços representa observações realizadas pelo próprio bot, não o histórico completo de preços da Steam.
- O envio Discord usa uma fila persistente com retentativas. Como o Discord não oferece chave de idempotência para mensagens, uma falha de conexão no instante da confirmação pode, raramente, causar uma mensagem duplicada.
