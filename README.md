# Steam Deals Bot

Bot Discord e painel web para monitorar ofertas da Steam Brasil.

## Recursos
- Coleta paginada de ofertas especiais da Steam Store (Brasil/BRL).
- Embeds premium no Discord e deduplicação de alertas.
- Histórico de preços observados pelo próprio bot no PostgreSQL.
- Slash commands: `/promocoes`, `/buscar`, `/preco`, `/monitorar`, `/favoritos`, `/ofertas_gratis`, `/top_descontos`, `/status`.
- Painel web protegido por senha: ofertas recentes, métricas e jogos catalogados.
- Docker e configuração Railway.

**Cobertura:** a Steam não oferece um endpoint público oficial que garanta um feed completo de todos os descontos ativos do catálogo inteiro. O coletor percorre páginas de busca de ofertas especiais e complementa com a vitrine de ofertas. A cobertura é ampla, mas não é uma garantia de 100% do catálogo.

## Rodar localmente
1. Copie `.env.example` para `.env` e preencha as credenciais.
2. Execute `docker compose up --build`.
3. Acesse `http://localhost:8000`.

## Railway
1. Crie um projeto em https://railway.com/.
2. Adicione um serviço PostgreSQL.
3. Adicione este repositório como serviço da aplicação.
4. Configure as variáveis listadas em `.env.example`.
5. Configure domínio em Settings → Networking → Generate Domain.
6. O `railway.json` define o comando de inicialização e health check.

Use `DATABASE_URL=${{Postgres.DATABASE_URL}}` como referência Railway. O código converte URLs PostgreSQL comuns para `asyncpg`.

## Discord
Crie uma aplicação no Discord Developer Portal, adicione um Bot e copie o token para `DISCORD_TOKEN`. Gere convite com scopes `bot` e `applications.commands`; permissões: View Channels, Send Messages, Embed Links e Read Message History. Copie o ID do canal com Developer Mode ativado e configure `DISCORD_CHANNEL_ID`.

## Variáveis importantes
- `DISCORD_TOKEN`, `DISCORD_CHANNEL_ID`, `DASHBOARD_PASSWORD`, `SESSION_SECRET`, `DATABASE_URL` (e `COOKIE_SECURE=true` em produção com HTTPS)
- `SCAN_INTERVAL_SECONDS=900`
- `MAX_SCAN_PAGES=10`
- `PAGE_SIZE=50`
- `REQUEST_DELAY_SECONDS=1.2`
- `MIN_DISCOUNT_PERCENT=1`
- `STEAM_COUNTRY=br`, `STEAM_LANGUAGE=brazilian`

## Observações
- O histórico começa na implantação; não representa preços históricos anteriores.
- Menor preço histórico significa menor preço observado pelo bot.
- Respeite os limites e a disponibilidade da Steam; evite aumentar agressivamente a frequência.
- Nunca publique `.env`, token Discord ou segredo de sessão.
