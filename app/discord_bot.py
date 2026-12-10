import logging
import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select, desc
from app.config import settings
from app.db import SessionLocal
from app.models import Game, Offer, TrackedGame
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
