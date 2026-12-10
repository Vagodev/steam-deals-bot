import logging
import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select, desc
from app.config import settings
from app.db import SessionLocal
from app.models import Game, Offer, TrackedGame, GuildPriceAlert, GuildConfig, GuildWatchedGame, GuildPriceChangePreference
from app.repository import latest_offers, stats
from app.steam import SteamClient

log = logging.getLogger(__name__)

def brl(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

class SteamDealsBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.default())
        self.steam = SteamClient()
    async def setup_hook(self):
        await self.tree.sync()
        log.info("Slash commands sincronizados.")
    async def on_ready(self):
        from app.health import record_operational_event
        await record_operational_event("discord", "connected", "O bot conectou ao Discord.")
        log.info("Discord conectado como %s.", self.user)

    async def on_disconnect(self):
        from app.health import record_operational_event
        await record_operational_event("discord", "disconnected", "A conexão com o Discord foi interrompida.", "warning")
        log.warning("Conexão com Discord interrompida.")
    async def close(self):
        await self.steam.close()
        await super().close()

bot = SteamDealsBot()

def build_embed(item, historical_low=False):
    embed = discord.Embed(
        title=f"🔥 {item['name']}"[:256], url=item["store_url"],
        description=f"**{item.get('discount_percent', 0)}% OFF**  ·  Steam Brasil",
        color=0x66C0F4
    )
    embed.add_field(name="Agora", value=f"**{brl(item['final_cents'])}**", inline=True)
    embed.add_field(name="Antes", value=brl(item["original_cents"]), inline=True)
    embed.add_field(name="Economia", value=brl(max(0, item["original_cents"] - item["final_cents"])), inline=True)
    if historical_low:
        embed.add_field(name="🏆 Histórico", value="Menor preço observado pelo bot", inline=False)
    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_footer(text="Steam Deals Bot • Preços em BRL • Confirme o preço na loja")
    return embed

@bot.tree.command(name="promocoes", description="Mostra as promoções recentes.")
async def promotions(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    async with SessionLocal() as s:
        rows = await latest_offers(s, 8)
    if not rows:
        await interaction.followup.send("Ainda não há ofertas registradas.", ephemeral=True); return
    embeds = []
    for offer, game in rows:
        embeds.append(build_embed({
            "name": game.name, "app_id": game.app_id, "final_cents": offer.final_cents,
            "original_cents": offer.original_cents, "discount_percent": offer.discount_percent,
            "store_url": game.store_url, "header_image": game.header_image
        }, offer.is_historical_low))
    await interaction.followup.send(embeds=embeds, ephemeral=True)

@bot.tree.command(name="buscar", description="Pesquisa um jogo na Steam.")
@app_commands.describe(nome="Nome do jogo")
async def search(interaction: discord.Interaction, nome: str):
    await interaction.response.defer(ephemeral=True)
    try: games = await bot.steam.search_games(nome, 5)
    except Exception:
        log.exception("Steam search failed")
        await interaction.followup.send("A Steam não respondeu. Tente novamente.", ephemeral=True); return
    if not games:
        await interaction.followup.send("Nenhum jogo encontrado.", ephemeral=True); return
    await interaction.followup.send("\n".join(f"**{g['name']}** — [Steam]({g['store_url']}) (`{g['app_id']}`)" for g in games), ephemeral=True)

@bot.tree.command(name="preco", description="Consulta o preço atual pelo AppID.")
@app_commands.describe(appid="ID do jogo na Steam")
async def price(interaction: discord.Interaction, appid: int):
    await interaction.response.defer(ephemeral=True)
    try: item = await bot.steam.app_details(appid)
    except Exception:
        log.exception("App details failed"); item = None
    if not item:
        await interaction.followup.send("Preço indisponível para esse AppID.", ephemeral=True); return
    await interaction.followup.send(embed=build_embed(item), ephemeral=True)

@bot.tree.command(name="monitorar", description="Adiciona um jogo à sua lista pessoal.")
@app_commands.describe(appid="ID do jogo na Steam")
async def track(interaction: discord.Interaction, appid: int):
    await interaction.response.defer(ephemeral=True)
    try:
        results = await bot.steam.search_games(str(appid), 1)
        details = await bot.steam.app_details(appid)
        if not details and not results:
            await interaction.followup.send("Não encontrei esse jogo.", ephemeral=True); return
        game_data = details or results[0]
        async with SessionLocal() as s:
            game = await s.get(Game, appid)
            if not game:
                s.add(Game(app_id=appid, name=game_data["name"], header_image=game_data["header_image"], store_url=game_data["store_url"]))
            exists = await s.scalar(select(TrackedGame).where(TrackedGame.user_id == interaction.user.id, TrackedGame.app_id == appid))
            if not exists: s.add(TrackedGame(user_id=interaction.user.id, app_id=appid))
            await s.commit()
        await interaction.followup.send(f"**{game_data['name']}** adicionado à sua lista.", ephemeral=True)
    except Exception:
        log.exception("Track failed")
        await interaction.followup.send("Não foi possível adicionar o jogo. Confira o AppID.", ephemeral=True)

@bot.tree.command(name="desmonitorar", description="Remove um jogo da sua lista pessoal.")
@app_commands.describe(appid="ID do jogo na Steam")
async def untrack(interaction: discord.Interaction, appid: int):
    async with SessionLocal() as s:
        row = await s.scalar(select(TrackedGame).where(
            TrackedGame.user_id == interaction.user.id, TrackedGame.app_id == appid
        ))
        if row:
            await s.delete(row)
            await s.commit()
    await interaction.response.send_message(
        "Jogo removido da sua lista." if row else "Esse jogo não estava na sua lista.",
        ephemeral=True,
    )

@bot.tree.command(name="favoritos", description="Lista seus jogos monitorados.")
async def favorites(interaction: discord.Interaction):
    async with SessionLocal() as s:
        rows = await s.execute(select(TrackedGame, Game).join(Game).where(TrackedGame.user_id == interaction.user.id))
        data = rows.all()
    if not data:
        await interaction.response.send_message("Lista vazia. Use `/monitorar appid:...`.", ephemeral=True); return
    await interaction.response.send_message("\n".join(f"• [{g.name}]({g.store_url}) (`{g.app_id}`)" for t, g in data), ephemeral=True)

@bot.tree.command(name="ofertas_gratis", description="Mostra jogos gratuitos observados.")
async def free_games(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    async with SessionLocal() as s:
        rows = await s.execute(select(Offer, Game).join(Game).where(Offer.is_free.is_(True)).order_by(desc(Offer.observed_at)).limit(10))
        data = rows.all()
    await interaction.followup.send("\n".join(f"• [{g.name}]({g.store_url})" for o, g in data) or "Nenhum jogo gratuito registrado.", ephemeral=True)

@bot.tree.command(name="top_descontos", description="Mostra os maiores descontos registrados.")
async def top_discounts(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    async with SessionLocal() as s:
        rows = await s.execute(select(Offer, Game).join(Game).order_by(desc(Offer.discount_percent)).limit(10))
        data = rows.all()
    await interaction.followup.send("\n".join(f"• **{o.discount_percent}% OFF** — [{g.name}]({g.store_url}) · {brl(o.final_cents)}" for o, g in data) or "Ainda não há ofertas.", ephemeral=True)

@bot.tree.command(name="status", description="Mostra o estado e as métricas do bot.")
async def status(interaction: discord.Interaction):
    async with SessionLocal() as s: data = await stats(s)
    await interaction.response.send_message(
        f"🟢 Bot ativo\\nJogos: **{data['games']}** · Ofertas: **{data['offers']}** · Alertas: **{data['notifications']}**",
        ephemeral=True)

# Configuração multi-servidor: cada servidor escolhe seu canal e seus filtros.
from app.models import GuildConfig

async def _get_guild_config(guild_id: int):
    async with SessionLocal() as session:
        return await session.get(GuildConfig, guild_id)

@bot.event
async def on_ready():
    log.info("BOT ONLINE: conectado como %s (%s)", bot.user, bot.user.id if bot.user else "?")

@bot.tree.command(name="configurar_canal", description="Define onde este servidor receberá promoções automáticas.")
@app_commands.describe(canal="Canal de texto que receberá as promoções")
@app_commands.checks.has_permissions(manage_guild=True)
async def configure_channel(interaction: discord.Interaction, canal: discord.TextChannel):
    if interaction.guild_id is None:
        await interaction.response.send_message("Este comando só pode ser usado dentro de um servidor.", ephemeral=True)
        return
    me = interaction.guild.me if interaction.guild else None
    perms = canal.permissions_for(me) if me else None
    if not perms or not perms.view_channel or not perms.send_messages or not perms.embed_links:
        await interaction.response.send_message(
            "Não tenho permissão para visualizar esse canal, enviar mensagens e incorporar links. Ajuste as permissões e tente novamente.",
            ephemeral=True,
        )
        return

    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            config = GuildConfig(
                guild_id=interaction.guild_id,
                channel_id=canal.id,
                min_discount_percent=settings.min_discount_percent,
                notify_free_games=settings.notify_free_games,
                notifications_enabled=True,
            )
            session.add(config)
        else:
            config.channel_id = canal.id
            config.notifications_enabled = True
        await session.commit()

    await interaction.response.send_message(
        f"Pronto! As promoções automáticas deste servidor serão publicadas em {canal.mention}. "
        f"A próxima verificação ocorrerá no ciclo do scanner (normalmente a cada {settings.scan_interval_seconds // 60} minutos).",
        ephemeral=True,
    )

@bot.tree.command(name="configurar_desconto", description="Define o desconto mínimo para alertas deste servidor.")
@app_commands.describe(percentual="Mínimo de 0 a 100 por cento")
@app_commands.checks.has_permissions(manage_guild=True)
async def configure_discount(interaction: discord.Interaction, percentual: app_commands.Range[int, 0, 100]):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        config.min_discount_percent = percentual
        await session.commit()
    await interaction.response.send_message(f"Desconto mínimo atualizado para **{percentual}%** neste servidor.", ephemeral=True)

@bot.tree.command(name="configurar_gratuitos", description="Ativa ou desativa alertas de jogos gratuitos neste servidor.")
@app_commands.describe(ativado="Se deve avisar quando jogos ficarem gratuitos")
@app_commands.checks.has_permissions(manage_guild=True)
async def configure_free_games(interaction: discord.Interaction, ativado: bool):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        config.notify_free_games = ativado
        await session.commit()
    await interaction.response.send_message(
        "Alertas de jogos gratuitos **ativados**." if ativado else "Alertas de jogos gratuitos **desativados**.",
        ephemeral=True,
    )

@bot.tree.command(name="pausar_alertas", description="Pausa as notificações automáticas deste servidor.")
@app_commands.checks.has_permissions(manage_guild=True)
async def pause_alerts(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        config.notifications_enabled = False
        await session.commit()
    await interaction.response.send_message("Alertas automáticos pausados neste servidor.", ephemeral=True)

@bot.tree.command(name="retomar_alertas", description="Retoma as notificações automáticas deste servidor.")
@app_commands.checks.has_permissions(manage_guild=True)
async def resume_alerts(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        config.notifications_enabled = True
        await session.commit()
    await interaction.response.send_message("Alertas automáticos retomados neste servidor.", ephemeral=True)

@bot.tree.command(name="configuracao_alertas", description="Mostra as configurações de promoções deste servidor.")
async def show_alert_config(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
    if config is None:
        await interaction.response.send_message("Este servidor ainda não configurou alertas. Use `/configurar_canal`.", ephemeral=True)
        return
    channel = bot.get_channel(config.channel_id)
    channel_text = channel.mention if channel else f"`{config.channel_id}` (canal não encontrado no cache)"
    await interaction.response.send_message(
        f"**Configuração de alertas**\nCanal: {channel_text}\n"
        f"Desconto mínimo: **{config.min_discount_percent}%**\n"
        f"Jogos gratuitos: **{'Sim' if config.notify_free_games else 'Não'}**\n"
        f"Alertas: **{'Ativos' if config.notifications_enabled else 'Pausados'}**",
        ephemeral=True,
    )

@configure_price_changes.error
@configure_channel.error
@configure_discount.error
@configure_free_games.error
@pause_alerts.error
@resume_alerts.error
async def guild_admin_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Você precisa da permissão **Gerenciar servidor** para alterar essas configurações."
    else:
        log.exception("Erro em comando de configuração multi-servidor", exc_info=error)
        message = "Não foi possível salvar a configuração. Consulte os logs do bot."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


@bot.tree.command(name="alerta_preco", description="Cria um alerta quando um jogo atingir seu preço-alvo.")
@app_commands.describe(appid="AppID do jogo (precisa estar catalogado)", preco="Preço-alvo em reais")
async def create_guild_price_alert(
    interaction: discord.Interaction,
    appid: int,
    preco: app_commands.Range[float, 0.01, 1000000.0],
):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    target_cents = int(round(preco * 100))
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message(
                "Configure primeiro o canal de notificações com `/configurar_canal`.", ephemeral=True
            )
            return
        game = await session.get(Game, appid)
        if game is None:
            await interaction.response.send_message(
                "Jogo ainda não catalogado. Aguarde aparecer no painel de ofertas e tente novamente.", ephemeral=True
            )
            return
        alert = GuildPriceAlert(guild_id=interaction.guild_id, app_id=appid, target_cents=target_cents)
        session.add(alert)
        await session.commit()
        alert_id = alert.id
        game_name = game.name
        channel_id = config.channel_id
    channel = bot.get_channel(channel_id)
    channel_text = channel.mention if channel else f"canal `{channel_id}`"
    await interaction.response.send_message(
        f"Alerta criado para **{game_name}** (AppID `{appid}`).\n"
        f"Quando o preço chegar a **{brl(target_cents)}** ou menos, avisarei em {channel_text}. "
        f"ID do alerta: `{alert_id}`.",
        ephemeral=True,
    )


@bot.tree.command(name="meus_alertas_preco", description="Lista os alertas de preço deste servidor.")
async def list_guild_price_alerts(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        rows = await session.execute(
            select(GuildPriceAlert, Game).join(Game, Game.app_id == GuildPriceAlert.app_id)
            .where(GuildPriceAlert.guild_id == interaction.guild_id)
            .order_by(desc(GuildPriceAlert.created_at), desc(GuildPriceAlert.id)).limit(20)
        )
        data = rows.all()
    if not data:
        await interaction.response.send_message("Este servidor ainda não tem alertas de preço.", ephemeral=True)
        return
    lines = []
    for alert, game in data:
        state = f"ATINGIDO por {brl(alert.triggered_price_cents)}" if alert.triggered_at else "monitorando"
        lines.append(f"`{alert.id}` · **{game.name}** — alvo {brl(alert.target_cents)} · {state}")
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@bot.tree.command(name="remover_alerta_preco", description="Remove um alerta de preço deste servidor.")
@app_commands.describe(alerta_id="ID exibido em /meus_alertas_preco")
async def remove_guild_price_alert(interaction: discord.Interaction, alerta_id: int):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        alert = await session.scalar(select(GuildPriceAlert).where(
            GuildPriceAlert.id == alerta_id,
            GuildPriceAlert.guild_id == interaction.guild_id,
        ))
        if alert is not None:
            await session.delete(alert)
            await session.commit()
    await interaction.response.send_message(
        "Alerta removido." if alert else "Não encontrei esse alerta neste servidor.",
        ephemeral=True,
    )


@bot.tree.command(name="monitorar_variacao", description="Acompanha mudanças de preço de um jogo neste servidor.")
@app_commands.describe(appid="AppID do jogo na Steam")
async def monitor_guild_price_changes(interaction: discord.Interaction, appid: int):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.followup.send("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        game = await session.get(Game, appid)
        if game is None:
            try:
                details = await bot.steam.app_details(appid)
            except Exception:
                log.exception("Não foi possível consultar AppID %s para monitoramento do servidor", appid)
                details = None
            if not details:
                await interaction.followup.send("Não encontrei esse jogo na Steam. Confira o AppID.", ephemeral=True)
                return
            game = Game(
                app_id=appid, name=details["name"], header_image=details.get("header_image"),
                store_url=details["store_url"],
            )
            session.add(game)
            await session.flush()
        exists = await session.scalar(select(GuildWatchedGame).where(
            GuildWatchedGame.guild_id == interaction.guild_id,
            GuildWatchedGame.app_id == appid,
        ))
        if exists:
            await interaction.followup.send(f"**{game.name}** já está sendo acompanhado neste servidor.", ephemeral=True)
            return
        session.add(GuildWatchedGame(guild_id=interaction.guild_id, app_id=appid))
        await session.commit()
        game_name = game.name
    await interaction.followup.send(
        f"Agora acompanho as variações de preço de **{game_name}** neste servidor. "
        "Use `/configurar_variacoes` para escolher quais mudanças serão publicadas.",
        ephemeral=True,
    )


@bot.tree.command(name="desmonitorar_variacao", description="Para de acompanhar as mudanças de preço de um jogo.")
@app_commands.describe(appid="AppID do jogo na Steam")
async def unmonitor_guild_price_changes(interaction: discord.Interaction, appid: int):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        row = await session.scalar(select(GuildWatchedGame).where(
            GuildWatchedGame.guild_id == interaction.guild_id,
            GuildWatchedGame.app_id == appid,
        ))
        if row:
            await session.delete(row)
            await session.commit()
    await interaction.response.send_message(
        "Jogo removido do monitoramento de variações deste servidor." if row
        else "Esse jogo não estava no monitoramento deste servidor.",
        ephemeral=True,
    )


@bot.tree.command(name="jogos_monitorados", description="Lista os jogos acompanhados por este servidor.")
async def list_guild_price_change_watches(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        rows = await session.execute(
            select(GuildWatchedGame, Game).join(Game, Game.app_id == GuildWatchedGame.app_id)
            .where(GuildWatchedGame.guild_id == interaction.guild_id)
            .order_by(Game.name.asc()).limit(40)
        )
        data = rows.all()
    if not data:
        await interaction.response.send_message(
            "Este servidor ainda não acompanha jogos. Use `/monitorar_variacao appid:...`.",
            ephemeral=True,
        )
        return
    await interaction.response.send_message(
        "**Jogos acompanhados neste servidor**\n" +
        "\n".join(f"• [{game.name}]({game.store_url}) (`{game.app_id}`)" for watch, game in data),
        ephemeral=True,
    )


@bot.tree.command(name="configurar_variacoes", description="Configura os avisos de variação de preço deste servidor.")
@app_commands.describe(
    quedas="Avisar quando o preço cair sem ser um novo recorde",
    novos_minimos="Avisar quando atingir um novo menor preço observado",
    aumentos="Avisar quando o preço subir",
    variacao_minima="Variação percentual mínima para enviar o aviso (0,1 a 100)",
)
@app_commands.checks.has_permissions(manage_guild=True)
async def configure_price_changes(
    interaction: discord.Interaction,
    quedas: bool = True,
    novos_minimos: bool = True,
    aumentos: bool = False,
    variacao_minima: app_commands.Range[float, 0.1, 100.0] = 1.0,
):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        if await session.get(GuildConfig, interaction.guild_id) is None:
            await interaction.response.send_message("Configure primeiro o canal com `/configurar_canal`.", ephemeral=True)
            return
        preference = await session.get(GuildPriceChangePreference, interaction.guild_id)
        if preference is None:
            preference = GuildPriceChangePreference(guild_id=interaction.guild_id)
            session.add(preference)
        preference.notify_drops = quedas
        preference.notify_new_lows = novos_minimos
        preference.notify_rises = aumentos
        preference.min_change_percent = float(variacao_minima)
        await session.commit()
    await interaction.response.send_message(
        "**Preferências de variação atualizadas**\n"
        f"Quedas: **{'Sim' if quedas else 'Não'}** · Novos mínimos: **{'Sim' if novos_minimos else 'Não'}** · "
        f"Aumentos: **{'Sim' if aumentos else 'Não'}**\n"
        f"Variação mínima: **{variacao_minima:.1f}%**. "
        "Essas opções afetam apenas os avisos de variação, não os alertas gerais de promoções.",
        ephemeral=True,
    )


@bot.tree.command(name="configuracao_variacoes", description="Mostra as preferências de variação de preço deste servidor.")
async def show_price_change_preferences(interaction: discord.Interaction):
    if interaction.guild_id is None:
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        preference = await session.get(GuildPriceChangePreference, interaction.guild_id)
        games = (await session.execute(select(GuildWatchedGame.app_id).where(
            GuildWatchedGame.guild_id == interaction.guild_id
        ))).all()
    p = preference
    await interaction.response.send_message(
        f"**Monitoramento de variações**\nJogos acompanhados: **{len(games)}**\n"
        f"Quedas: **{'Sim' if (p.notify_drops if p else True) else 'Não'}** · "
        f"Novos mínimos: **{'Sim' if (p.notify_new_lows if p else True) else 'Não'}** · "
        f"Aumentos: **{'Sim' if (p.notify_rises if p else False) else 'Não'}**\n"
        f"Variação mínima: **{(p.min_change_percent if p else 1.0):.1f}%**",
        ephemeral=True,
    )
