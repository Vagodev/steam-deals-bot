from sqlalchemy import select, func, desc
import json
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import Game, Offer, PriceObservation, Notification, GuildNotification, utcnow

def offer_key(item):
    return f'{item["app_id"]}:{item["final_cents"]}:{item["discount_percent"]}'

async def save_offer(session: AsyncSession, item):
    game = await session.get(Game, item["app_id"])
    if not game:
        game = Game(app_id=item["app_id"], name=item["name"], header_image=item["header_image"], store_url=item["store_url"], categories=json.dumps(item.get("categories") or [], ensure_ascii=False), popular_tags=json.dumps(item.get("popular_tags") or [], ensure_ascii=False), popular_tags_checked_at=utcnow() if item.get("popular_tags") is not None else None, genres=json.dumps(item.get("genres") or [], ensure_ascii=False), genres_checked_at=utcnow() if item.get("metadata_checked") else None)
        session.add(game)
    else:
        game.name, game.header_image, game.store_url = item["name"], item["header_image"], item["store_url"]
        # Preserve previously discovered categories when this Steam response is empty.
        categories = item.get("categories") or []
        if categories:
            game.categories = json.dumps(categories, ensure_ascii=False)
        if item.get("popular_tags"):
            game.popular_tags = json.dumps(item["popular_tags"], ensure_ascii=False)
            game.popular_tags_checked_at = utcnow()
        if item.get("genres"):
            game.genres = json.dumps(item["genres"], ensure_ascii=False)
        if item.get("metadata_checked"):
            game.genres_checked_at = utcnow()
    previous = game.lowest_price_cents
    is_low = previous is None or item["final_cents"] < previous
    if is_low:
        game.lowest_price_cents = item["final_cents"]
    offer = Offer(app_id=item["app_id"], original_cents=item["original_cents"],
        final_cents=item["final_cents"], discount_percent=item["discount_percent"],
        is_free=item["is_free"], is_historical_low=bool(is_low))
    session.add(offer)
    session.add(PriceObservation(app_id=item["app_id"], final_cents=item["final_cents"], original_cents=item["original_cents"]))
    await session.flush()
    return offer, bool(is_low)

async def should_notify(session, item):
    key = offer_key(item)
    result = await session.scalar(select(Notification.id).where(
        Notification.app_id == item["app_id"], Notification.offer_key == key).limit(1))
    return result is None

async def record_notification(session, item, message_id):
    session.add(Notification(app_id=item["app_id"], offer_key=offer_key(item), discord_message_id=message_id))

async def latest_offers(session, limit=30):
    result = await session.execute(select(Offer, Game).join(Game, Game.app_id == Offer.app_id).order_by(desc(Offer.observed_at)).limit(limit))
    return result.all()

async def stats(session):
    return {
        "games": await session.scalar(select(func.count(Game.app_id))) or 0,
        "offers": await session.scalar(select(func.count(Offer.id))) or 0,
        "notifications": (await session.scalar(select(func.count(Notification.id))) or 0) + (await session.scalar(select(func.count(GuildNotification.id))) or 0),
    }
