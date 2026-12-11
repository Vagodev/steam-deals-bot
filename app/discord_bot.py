import logging
import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select
from app.config import settings
from app.db import SessionLocal
from app.models import GuildConfig
from app.steam import SteamClient
from app.repository import latest_offers

log = logging.getLogger(__name__)


def brl(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class SteamDealsBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=discord.Intents.default())
        self.steam = SteamClient()

    async def setup_hook(self):
        await self.tree.sync()
        log.info("Comandos simples do bot sincronizados.")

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
        description=f"**{item.get('discount_percent', 0)}% OFF** · Steam Brasil",
        color=0x66C0F4,
    )
    embed.add_field(name="Preço promocional", value=f"**{brl(item['final_cents'])}**", inline=True)
    embed.add_field(name="Preço original", value=brl(item["original_cents"]), inline=True)
    categories = item.get("categories") or []
    if categories:
        embed.add_field(name="🎮 Categoria", value=" · ".join(str(x) for x in categories[:4]), inline=False)
    popular_tags = item.get("popular_tags") or []
    if popular_tags:
        embed.add_field(name="🏷️ Marcadores populares", value=" · ".join(str(x) for x in popular_tags[:8])[:1024], inline=False)
    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_footer(text="Steam Deals Bot · Promoções automáticas · Confira na Steam")
    return embed


def guild_only(interaction: discord.Interaction) -> bool:
    return interaction.guild_id is not None


@bot.tree.command(name="iniciar", description="Inicia as promoções automáticas neste servidor.")
@app_commands.describe(canal="Canal onde o bot publicará todas as promoções")
@app_commands.checks.has_permissions(manage_guild=True)
async def start_service(interaction: discord.Interaction, canal: discord.TextChannel):
    if not guild_only(interaction):
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    me = interaction.guild.me if interaction.guild else None
    perms = canal.permissions_for(me) if me else None
    if not perms or not perms.view_channel or not perms.send_messages or not perms.embed_links:
        await interaction.response.send_message("Preciso de permissão para visualizar o canal, enviar mensagens e incorporar links.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            config = GuildConfig(guild_id=interaction.guild_id, channel_id=canal.id,
                                 min_discount_percent=0, notify_free_games=True, notifications_enabled=True)
            session.add(config)
        else:
            config.channel_id = canal.id
            config.min_discount_percent = 0
            config.notify_free_games = True
            config.notifications_enabled = True
        await session.commit()
    await interaction.response.send_message(
        f"✅ Serviço iniciado! Todas as promoções encontradas serão publicadas automaticamente em {canal.mention}. "
        "Use /pausar para interromper as mensagens e /retomar para voltar a receber.",
        ephemeral=True,
    )


@bot.tree.command(name="pausar", description="Pausa as mensagens automáticas de promoções neste servidor.")
@app_commands.checks.has_permissions(manage_guild=True)
async def pause_service(interaction: discord.Interaction):
    if not guild_only(interaction):
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("O serviço ainda não foi iniciado. Use /iniciar primeiro.", ephemeral=True)
            return
        config.notifications_enabled = False
        await session.commit()
    await interaction.response.send_message("⏸️ Mensagens pausadas neste servidor. Use /retomar quando quiser voltar.", ephemeral=True)


@bot.tree.command(name="retomar", description="Retoma as mensagens automáticas de promoções neste servidor.")
@app_commands.checks.has_permissions(manage_guild=True)
async def resume_service(interaction: discord.Interaction):
    if not guild_only(interaction):
        await interaction.response.send_message("Use este comando dentro de um servidor.", ephemeral=True)
        return
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, interaction.guild_id)
        if config is None:
            await interaction.response.send_message("O serviço ainda não foi iniciado. Use /iniciar primeiro.", ephemeral=True)
            return
        config.notifications_enabled = True
        await session.commit()
    await interaction.response.send_message("▶️ Mensagens retomadas! As próximas promoções serão publicadas automaticamente.", ephemeral=True)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        message = "Somente administradores ou usuários com permissão Gerenciar servidor podem controlar o bot."
    else:
        log.exception("Erro em comando slash", exc_info=error)
        message = "Não foi possível executar o comando. Tente novamente."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)
