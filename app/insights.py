from datetime import timezone
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select, func, desc
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import Game, Offer, PriceAlert, GuildPriceAlert, PriceObservation

router = APIRouter()


def auth(request):
    return request.session.get("authenticated") is True


@router.get("/insights", response_class=HTMLResponse)
async def insights_page(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Inteligência · Steam Deals</title><style>
:root{--bg:#101820;--panel:#182630;--line:#2c4351;--text:#e8f0f5;--muted:#91a6b3;--blue:#66c0f4;--green:#9bdc5b}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 50% -20%,#24465b 0,transparent 48%),var(--bg);color:var(--text);font:14px system-ui}.layout{max-width:1250px;margin:auto;padding:26px 24px 60px}
a{color:var(--blue);text-decoration:none}.nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:28px}.nav a,.btn{padding:9px 13px;border:1px solid var(--line);border-radius:9px;color:var(--text);background:#182630}
h1{font-size:27px;margin:0 0 5px}.muted{color:var(--muted)}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:22px 0}
.card,.panel{background:linear-gradient(145deg,#1b2b36,#17242e);border:1px solid var(--line);border-radius:13px;padding:17px}.card small{color:var(--muted)}.card strong{display:block;font-size:27px;margin-top:8px}
.columns{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}.panel h2{font-size:18px;margin:0 0 14px}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-size:11px;text-transform:uppercase}tr:last-child td{border:0}
.tag{display:inline-block;background:#233b2c;color:var(--green);border-radius:7px;padding:4px 7px;font-size:11px}.empty{padding:20px;color:var(--muted);text-align:center}
@media(max-width:850px){.stats{grid-template-columns:repeat(2,1fr)}.columns{grid-template-columns:1fr}}@media(max-width:520px){.layout{padding:18px 13px}.card strong{font-size:22px}}
</style><main class="layout"><nav class="nav"><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/favorites">★ Favoritos</a><a href="/alerts">◉ Alertas</a><a href="/insights">◈ Inteligência</a><a href="/logout">Sair</a></nav>
<h1>◈ Inteligência de ofertas</h1><p class="muted">Acompanhe alertas atingidos, jogos monitorados e oportunidades observadas pelo scanner.</p>
<div class="stats" id="stats"><div class="card">Carregando…</div></div>
<div class="columns"><section class="panel"><h2>Maiores descontos observados</h2><div id="top"></div></section>
<section class="panel"><h2>Alertas de preço atingidos</h2><div id="history"></div></section></div>
<p class="muted" style="margin-top:18px;font-size:12px">A economia potencial é calculada por jogo com base na diferença entre preço original e preço atual da última oferta registrada. É uma estimativa por unidade, não uma economia efetivamente realizada. Os dados refletem somente o período observado pelo bot.</p></main>
<script>
const fmt=c=>'R$ '+(Number(c||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){const r=await fetch('/api/insights');if(!r.ok)throw Error();const d=await r.json();
const cards=[['Jogos favoritos',d.favorites],['Alertas do painel ativos',d.dashboard_active],['Alertas do Discord ativos',d.discord_active],['Alertas já atingidos',d.triggered_total],['Observações nos últimos 30 dias',d.observations_30d],['Economia potencial por unidade',fmt(d.potential_savings_cents)]];
document.querySelector('#stats').innerHTML=cards.map(x=>'<div class="card"><small>'+x[0]+'</small><strong>'+x[1]+'</strong></div>').join('');
document.querySelector('#top').innerHTML=d.top_discounts.length?'<table><thead><tr><th>Jogo</th><th>Desconto</th><th>Preço</th></tr></thead><tbody>'+d.top_discounts.map(x=>'<tr><td><a href="/game/'+x.app_id+'">'+esc(x.name)+'</a></td><td><span class="tag">'+x.discount+'% OFF</span></td><td>'+fmt(x.final_cents)+'</td></tr>').join('')+'</tbody></table>':'<div class="empty">Ainda não há ofertas.</div>';
document.querySelector('#history').innerHTML=d.triggered.length?'<table><thead><tr><th>Jogo / servidor</th><th>Alvo</th><th>Preço atingido</th><th>Data</th></tr></thead><tbody>'+d.triggered.map(x=>'<tr><td>'+esc(x.name)+'<div class="muted">'+esc(x.source)+'</div></td><td>'+fmt(x.target_cents)+'</td><td>'+fmt(x.triggered_price_cents)+'</td><td class="muted">'+esc(x.triggered_at)+'</td></tr>').join('')+'</tbody></table>':'<div class="empty">Nenhum alerta atingido ainda.</div>';
}
load().catch(()=>document.querySelector('#stats').innerHTML='<div class="empty">Não foi possível carregar os indicadores.</div>');
</script></html>"""
    return HTMLResponse(page)


@router.get("/api/insights")
async def api_insights(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        favorites = await session.scalar(select(func.count(Game.app_id)).where(
            Game.app_id.in_(select(PriceObservation.app_id).where(PriceObservation.app_id == -1))
        )) if False else None
        from app.models import DashboardFavorite
        favorites = await session.scalar(select(func.count(DashboardFavorite.app_id))) or 0
        dashboard_active = await session.scalar(select(func.count(PriceAlert.id)).where(
            PriceAlert.enabled.is_(True), PriceAlert.triggered_at.is_(None)
        )) or 0
        dashboard_hit = await session.scalar(select(func.count(PriceAlert.id)).where(
            PriceAlert.triggered_at.is_not(None)
        )) or 0
        discord_active = await session.scalar(select(func.count(GuildPriceAlert.id)).where(
            GuildPriceAlert.enabled.is_(True), GuildPriceAlert.triggered_at.is_(None)
        )) or 0
        discord_hit = await session.scalar(select(func.count(GuildPriceAlert.id)).where(
            GuildPriceAlert.triggered_at.is_not(None)
        )) or 0
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        observations_30d = await session.scalar(select(func.count(PriceObservation.id)).where(
            PriceObservation.observed_at >= cutoff
        )) or 0
        latest_ids = select(func.max(Offer.id).label("offer_id")).group_by(Offer.app_id).subquery()
        latest_rows = (await session.execute(
            select(Offer, Game).join(latest_ids, Offer.id == latest_ids.c.offer_id)
            .join(Game, Game.app_id == Offer.app_id)
        )).all()
        potential_savings = sum(max(0, offer.original_cents - offer.final_cents)
                                for offer, game in latest_rows if offer.discount_percent > 0)
        top_rows = sorted(
            [(offer, game) for offer, game in latest_rows if offer.discount_percent > 0],
            key=lambda pair: (pair[0].discount_percent, pair[0].original_cents-pair[0].final_cents),
            reverse=True
        )[:10]
        triggered = []
        dashboard_rows = (await session.execute(
            select(PriceAlert, Game).join(Game, Game.app_id == PriceAlert.app_id)
            .where(PriceAlert.triggered_at.is_not(None))
        )).all()
        for alert, game in dashboard_rows:
            triggered.append({
                "name": game.name, "source": "Painel", "target_cents": alert.target_cents,
                "triggered_price_cents": alert.triggered_price_cents,
                "triggered_at": alert.triggered_at.isoformat() if alert.triggered_at else "",
                "_sort": alert.triggered_at,
            })
        guild_rows = (await session.execute(
            select(GuildPriceAlert, Game).join(Game, Game.app_id == GuildPriceAlert.app_id)
            .where(GuildPriceAlert.triggered_at.is_not(None))
        )).all()
        for alert, game in guild_rows:
            triggered.append({
                "name": game.name, "source": f"Discord · servidor {alert.guild_id}",
                "target_cents": alert.target_cents, "triggered_price_cents": alert.triggered_price_cents,
                "triggered_at": alert.triggered_at.isoformat() if alert.triggered_at else "",
                "_sort": alert.triggered_at,
            })
    triggered.sort(key=lambda x: x["_sort"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    for item in triggered:
        item.pop("_sort", None)
        try:
            item["triggered_at"] = datetime.fromisoformat(item["triggered_at"]).astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")
        except (ValueError, TypeError):
            pass
    return {
        "favorites": favorites, "dashboard_active": dashboard_active,
        "discord_active": discord_active, "triggered_total": dashboard_hit + discord_hit,
        "observations_30d": observations_30d, "potential_savings_cents": potential_savings,
        "top_discounts": [{
            "app_id": int(game.app_id), "name": game.name,
            "discount": offer.discount_percent, "final_cents": offer.final_cents
        } for offer, game in top_rows],
        "triggered": triggered[:20],
    }
