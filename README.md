# Steam Deals Bot

Bot Discord e painel web para monitorar ofertas da Steam Brasil.

## Recursos
- Coleta paginada de ofertas especiais da Steam Store (Brasil/BRL).
- Embeds premium no Discord e deduplicação de alertas por servidor.
- Painel web protegido por senha, com visão geral, métricas, listagem de ofertas com filtros, catálogo de jogos, calendário sazonal e gráficos de histórico por jogo.
- API interna do painel para resumo, busca/filtragem de ofertas e consulta das observações de preço por AppID.
- Histórico de preços observados pelo próprio bot no PostgreSQL.
- Slash commands: `/promocoes`, `/buscar`, `/preco`, `/monitorar`, `/favoritos`, `/ofertas_gratis`, `/top_descontos`, `/status`.
- Docker e configuração Railway.

**Cobertura:** a Steam não oferece um endpoint público oficial que garanta um feed completo de todos os descontos ativos do catálogo inteiro. O coletor percorre páginas de busca de ofertas especiais e complementa com a vitrine de ofertas. A cobertura é ampla, mas não é uma garantia de 100% do catálogo.

## Painel web
- `/`: visão geral e ofertas observadas recentemente.
- `/offers`: filtros por nome/AppID, desconto mínimo, preço máximo, jogos gratuitos e ordenação.
- `/games`: catálogo de jogos já encontrados pelo coletor.
- `/api/summary`, `/api/offers` e `/api/history/{app_id}`: endpoints internos protegidos pela sessão do painel.

Os valores e o histórico refletem somente o que o scanner observou desde sua instalação. A listagem do painel não deve ser interpretada como cobertura integral do catálogo Steam.

## Alertas personalizados de preço\n- Acesse `/alerts` para criar alertas com preço-alvo em reais para jogos já catalogados.\n- O scanner verifica os alertas a cada ciclo e registra quando o preço observado fica igual ou abaixo do alvo. Cada alerta é acionado uma única vez; ele permanece no painel para consulta ou remoção.\n- Nesta etapa, os alertas são registrados no painel. O envio desses alertas personalizados para canais Discord será configurado em uma etapa posterior, sem interferir nos alertas gerais por servidor.\n\n## Notificações inteligentes de monitoramento
- Acesse `/notifications` para consultar mudanças de preço detectadas nos jogos da lista `/watchlist`.
- O scanner registra uma notificação quando o preço observado muda: queda, novo menor preço observado pelo bot ou aumento. Preços iguais não geram avisos repetidos.
- As notificações são internas ao painel, podem ser marcadas como lidas individualmente ou em conjunto e não enviam mensagens extras aos servidores Discord.
- O histórico começa a ser formado a partir das observações feitas após a ativação desse recurso.

## Monitoramento de jogos
- Acesse `/watchlist` para manter uma lista de jogos acompanhados, separada dos favoritos e dos alertas de preço.
- O painel compara as duas observações mais recentes do scanner e indica queda, alta ou estabilidade, com variação em reais e percentual.
- Uma última observação com 48 horas ou mais é sinalizada como antiga. Isso não confirma o fim de uma promoção, pois o feed da Steam não garante cobertura integral de todas as ofertas.

## Inteligência do painel
- Acesse `/insights` para acompanhar alertas ativos e atingidos, volume de observações recentes, maiores descontos e economia potencial estimada por unidade.
- A economia potencial é uma estimativa calculada sobre a última oferta observada por jogo; não representa compras realizadas ou economia efetivamente obtida.

## Calendário e histórico no painel
- Acesse `/calendar` para ver promoções sazonais anunciadas oficialmente e a contagem regressiva em dias, usando a data de Brasília.
- Clique no nome de um jogo na listagem de ofertas para abrir `/game/{app_id}` e visualizar as observações de preço coletadas pelo bot.
- Datas de promoções são informadas pela documentação Steamworks e podem mudar; eventos ainda sem data confirmada não recebem contagem regressiva.

## Segurança do dashboard
- Não existe senha administrativa padrão: defina `DASHBOARD_USERNAME` e uma `DASHBOARD_PASSWORD` forte no ambiente. Se a senha estiver vazia, o login fica desabilitado.
- Defina `SESSION_SECRET` com pelo menos 32 caracteres aleatórios e exclusivos. Se omitido, o processo gera um segredo aleatório para aquela execução; sessões anteriores deixam de valer após reiniciar.
- Em produção com HTTPS, use `COOKIE_SECURE=true`. O cookie de sessão é HTTP-only, SameSite Strict, tem validade máxima de 12 horas e usa um nome próprio. Para desenvolvimento local em HTTP, `COOKIE_SECURE=false` pode ser usado.
- O login limita a 5 tentativas por IP em uma janela de 15 minutos. O contador é mantido em memória por processo; reiniciar ou escalar para várias instâncias reinicia/divide essa limitação.
- Requisições que alteram estado (POST/PUT/PATCH/DELETE) exigem Origin ou Referer correspondente ao Host, bloqueando requisições cross-origin. O logout é realizado por POST.
- Configure a senha e o segredo de sessão fora do repositório. Nunca coloque credenciais reais no `.env.example`, no GitHub ou em logs.

## Rodar localmente
1. Copie `.env.example` para `.env`; defina uma senha administrativa forte e gere um `SESSION_SECRET` aleatório com pelo menos 32 caracteres. Para gerar, use `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Para execução local em HTTP, mantenha `COOKIE_SECURE=false`; em produção com HTTPS, configure `COOKIE_SECURE=true`.
3. Execute `docker compose up --build`.
4. Acesse `http://localhost:8000`.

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

## Configuração multi-servidor do Discord

O mesmo bot pode atender vários servidores Discord usando a mesma instalação Railway e o mesmo banco PostgreSQL. Cada servidor mantém seu próprio canal e seus próprios filtros.

1. Convide o bot para cada servidor com os escopos `bot` e `applications.commands`.
2. No servidor, um administrador com a permissão **Gerenciar servidor** executa `/configurar_canal` e escolhe o canal de promoções.
3. Opcionalmente, configure `/configurar_desconto` (0 a 100) e `/configurar_gratuitos`.
4. Consulte `/configuracao_alertas`, pause com `/pausar_alertas` ou retome com `/retomar_alertas`.

Os alertas são deduplicados por servidor: uma oferta enviada em um servidor não impede que seja enviada aos demais. O scanner continua usando `SCAN_INTERVAL_SECONDS` para definir a frequência de consulta à Steam. O canal antigo definido em `DISCORD_CHANNEL_ID` continua funcionando para compatibilidade; se um servidor configurar exatamente esse mesmo canal, ele não receberá mensagens duplicadas.

As tabelas `guild_configs` e `guild_notifications` são criadas automaticamente na inicialização. Não é necessário apagar ou recriar o banco existente.


## Saúde e monitoramento operacional
- Acesse `/health` no dashboard para consultar o estado do scanner, Discord e PostgreSQL.
- `/api/health` fornece status do sistema, tempo ativo, latência do banco e do Discord, servidores conectados, duração e resultado do último ciclo do scanner, erros e intervalo configurado.
- A página atualiza os indicadores automaticamente a cada 15 segundos.
- O estado do scanner é mantido em memória e reinicia junto com o processo; os contadores não são um histórico persistente de execuções.
- O endpoint exige autenticação da sessão do dashboard. O health check do banco executa somente `SELECT 1`.

### Logs operacionais
- Acesse `/operations` ou use o link **Logs** no dashboard para consultar eventos persistidos no PostgreSQL.
- O histórico registra início e conclusão de ciclos do scanner, falhas gerais de ciclo, falhas nas consultas da Steam e conexão/desconexão do Discord.
- A API autenticada `GET /api/operations/events` retorna até 200 eventos recentes; a página permite filtrar por nível e origem.
- Os registros guardam mensagens-resumo controladas pelo aplicativo, não exceções brutas, tokens, URLs de conexão ou credenciais.
- Os eventos começam a ser coletados após a implantação desta versão; não existe preenchimento retroativo. Se o PostgreSQL estiver indisponível, novos eventos não poderão ser persistidos durante a falha.

### Alertas administrativos
- Acesse `/admin-alerts` para consultar alertas ativos e resolvidos e ajustar os limites de detecção.
- O monitor verifica a cada 30 segundos se o scanner excedeu o prazo configurado, se há erros consecutivos, se o Discord permanece desconectado após a tolerância e se o PostgreSQL responde.
- Limites padrão: scanner atrasado após 2 intervalos de coleta, 3 erros consecutivos e 120 segundos de tolerância para conexão Discord.
- O multiplicador de atraso aceita 1 a 10; o limite de erros aceita 1 a 20; a tolerância Discord aceita 30 a 1800 segundos.
- Alertas ativos são deduplicados e passam para resolvidos automaticamente quando a condição deixa de existir. A página mostra até 100 ocorrências recentes.
- É possível marcar alertas individualmente ou em conjunto como lidos. O estado de leitura fica em uma tabela separada, sem alterar a estrutura das tabelas de alertas já existentes; uma nova recorrência volta a ficar não lida.
- O scanner recebe tolerância durante a inicialização: o primeiro ciclo só é considerado atrasado quando ultrapassa o prazo contado do início do ciclo (ou do processo, se a tarefa nem chegou a iniciar).
- Os alertas são internos ao dashboard. Não enviam mensagens para servidores Discord.
- O monitor começa a avaliar após a implantação e cria as tabelas novas automaticamente pelo `create_all()`.

## Administração multi-servidor
- Acesse `/servers` no dashboard para visualizar os servidores que configuraram `/configurar_canal`, seus canais, estado das notificações, jogos monitorados, alertas de preço e volume de mensagens enviadas.
- O painel permite pausar ou retomar as notificações gerais de cada servidor individualmente. Essa ação equivale a `/pausar_alertas` e `/retomar_alertas` e não altera as preferências dos outros servidores.
- A identificação é feita pelo ID do servidor Discord; nomes amigáveis não são persistidos pelo bot.
- O resumo é atualizado sob demanda e usa os registros armazenados no PostgreSQL.

### Monitoramento de variações de preço no Discord
- Cada servidor pode manter sua própria lista, independente do monitoramento do painel e dos demais servidores.
- Use `/monitorar_variacao appid:...` para acompanhar um jogo, `/desmonitorar_variacao appid:...` para removê-lo e `/jogos_monitorados` para consultar a lista.
- Administradores podem configurar `/configurar_variacoes`: quedas, novos menores preços observados, aumentos e variação percentual mínima. `/configuracao_variacoes` mostra as preferências atuais.
- Por padrão, quedas e novos menores preços são avisados; aumentos ficam desativados. A variação mínima padrão é 1%.
- As mensagens usam o canal definido em `/configurar_canal` e respeitam `/pausar_alertas`. O envio é deduplicado por servidor e evento de preço.
- A comparação é feita entre observações sucessivas do scanner. Um novo menor preço significa o menor valor observado pelo bot desde que começou a coletar, não necessariamente o menor preço histórico de toda a Steam.

### Alertas de preço no Discord
- Em cada servidor, um administrador configura o canal com `/configurar_canal`.
- Use `/alerta_preco appid:... preco:...` para criar um alerta de preço-alvo naquele servidor.
- Consulte os alertas com `/meus_alertas_preco` e remova um deles com `/remover_alerta_preco alerta_id:...`.
- Quando o preço monitorado atingir o alvo, o bot envia uma mensagem no canal configurado. Se o canal for alterado depois, o alerta usa o novo canal. Alertas respeitam a pausa geral do servidor.
- Alertas do Discord são independentes dos alertas criados no painel administrativo.


### Entrega durável de alertas de preço
- Alertas de preço-alvo de servidores são registrados na tabela nova `discord_outbox` na mesma transação que marca o alerta como atingido.
- O scanner entrega os itens pendentes após confirmar a transação. Se o Discord estiver indisponível ou o envio falhar, o item permanece pendente e é tentado novamente em ciclos seguintes.
- Antes de entregar, o worker respeita o estado atual de pausa do servidor e usa o canal atualmente configurado.
- A chave de deduplicação é única por alerta, impedindo que o mesmo alerta gere várias intenções de entrega.
- O mecanismo reduz perda de notificações em reinicializações e falhas transitórias, mas não oferece garantia matemática de entrega exatamente uma vez: se o Discord aceitar a mensagem e a conexão cair antes de o banco registrar a confirmação, uma repetição ainda pode ocorrer.
- A tabela é criada automaticamente pelo `create_all()`; não altera nem remove tabelas existentes.


### Outbox para promoções e variações de preço
- Promoções gerais por servidor e notificações de variação de preço também são enfileiradas no PostgreSQL antes do envio ao Discord.
- As intenções e seus marcadores de deduplicação são gravados na mesma transação do ciclo. A confirmação de envio atualiza o registro correspondente com o ID da mensagem.
- As preferências de variação, filtros de promoção, pausa do servidor e canal configurado continuam sendo respeitados. Itens pendentes usam o canal atual do servidor quando forem entregues.
- A compatibilidade com o canal global legado `DISCORD_CHANNEL_ID` permanece no caminho de envio anterior; a fila cobre as entregas configuradas por servidor.
- O worker continua com tentativas posteriores para falhas transitórias. Como o Discord não oferece idempotência de envio, uma queda após aceitar a mensagem e antes da confirmação no banco ainda pode ocasionar duplicata.


### Outbox para o canal global legado
- O canal definido em `DISCORD_CHANNEL_ID` também grava a intenção de promoção na `discord_outbox` dentro da transação do scanner.
- A fila mantém o AppID e a chave da oferta para deduplicação, e atualiza o registro legado `notifications` com o ID da mensagem após o envio.
- O destino legado é identificado internamente por `guild_id=0`; ele não depende de uma configuração `guild_configs`, pois é um canal configurado por variável de ambiente.
- O envio legado não exige que o bot esteja conectado no momento da coleta: a mensagem permanece pendente até uma tentativa posterior.
- A entrega continua sujeita à limitação de idempotência do Discord descrita acima.


### Retentativas e mensagens problemáticas da Outbox
- Acesse `/outbox` no painel para consultar pendências, envios concluídos e mensagens isoladas após falhas.
- Falhas transitórias recebem backoff exponencial com jitter: começa em aproximadamente 1 minuto e cresce até o teto de 6 horas. Itens aguardando o próximo horário não são tentados em todo ciclo do scanner.
- Erros permanentes de permissão/destino ou payload inválido vão diretamente para `dead`; falhas transitórias são isoladas após 8 tentativas.
- A página mostra tentativas, classe da última falha e horário previsto da próxima tentativa, sem exibir payloads nem exceções completas.
- Um administrador pode reprocessar manualmente uma mensagem problemática. Isso reinicia o contador e a agenda, preservando a chave de deduplicação original.
- O estado de agendamento fica em uma tabela nova `discord_outbox_state`; a tabela existente `discord_outbox` não recebe novas colunas. A tabela é criada automaticamente pelo `create_all()`.


### Métricas de entrega Discord
- A página `/outbox` apresenta o desempenho das tentativas concluídas nos últimos 30 dias: taxa de sucesso, falhas e duração média.
- O detalhamento por servidor separa canal global legado, sucessos, falhas, taxa de sucesso e tempo médio.
- Cada tentativa concluída gera um registro em `discord_outbox_attempts`; resultados não são inferidos apenas pelo estado atual da fila.
- Tentativas interrompidas abruptamente antes de registrar o resultado não entram nas métricas de sucesso/falha. O agendamento e os estados pendentes continuam sendo controlados pela Outbox.
- Métricas começam a ser acumuladas após a implantação desta versão; não há reconstrução retroativa confiável das tentativas anteriores.


### Diagnóstico de falhas de entrega Discord
- A mesma área também mostra o estado global da conexão Discord em tempo real (desativado, conectando/desconectado ou online), latência e quantidade de servidores conectados. Esse indicador é separado dos diagnósticos por servidor: estar online não comprova permissões em cada canal, e estar desconectado pode explicar falhas simultâneas em vários destinos.
- A página /outbox apresenta um diagnóstico por servidor com base nas falhas persistidas nos últimos 30 dias e no volume atual de mensagens pendentes/problemáticas.
- O painel diferencia recusas de permissão (403/Forbidden), destinos não encontrados/inacessíveis, erros HTTP, rate limit (429), payload inválido e falhas recorrentes sem causa específica.
- O diagnóstico inclui evidências, canal(is) relacionados e recomendações operacionais. O painel não altera permissões, configurações dos servidores nem reprocessa mensagens automaticamente.
- A classe NotFound não prova que o canal foi excluído: também pode indicar que o destino está inacessível ao bot. As evidências históricas não substituem uma verificação ao vivo das permissões.
- A API autenticada GET /api/outbox/diagnostics fornece os diagnósticos agregados. As evidências começam a ser acumuladas após a implantação do registro de tentativas; a janela exibida é de 30 dias.
- O botão **Verificar canais agora** consulta ao vivo as permissões efetivas de cada canal configurado: visualizar canal, enviar mensagens (ou enviar em threads) e incorporar links. A verificação é somente leitura, não altera permissões e informa separadamente canais inexistentes, inacessíveis ou associados ao servidor errado. O endpoint autenticado é `GET /api/outbox/channel-permissions`.


### Histórico de disponibilidade dos canais
- Cada execução manual de **Verificar canais agora** grava um snapshot por canal configurado na tabela `channel_permission_checks`.
- O painel agrupa snapshots em incidentes: início na primeira verificação com falha e fim na primeira verificação posterior com sucesso.
- A duração é estimada entre verificações observadas, não uma medição contínua; não há histórico retroativo anterior à implantação desta versão.
- API autenticada: `GET /api/outbox/channel-permission-history`. A tabela nova é criada pelo `create_all()`, sem alterar colunas existentes.
