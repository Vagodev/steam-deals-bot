from datetime import timezone
from collections import defaultdict
import time
import hmac
from html import escape
from urllib.parse import quote

from fastapi import APIRouter, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy import select, func, desc, asc
from starlette.status import HTTP_303_SEE_OTHER

from app.config import settings
from app.db import SessionLocal
from app.models import DiscordOutbox, DiscordOutboxState, DiscordOutboxAttempt, ChannelPermissionCheck, utcnow, Game, Offer, PriceObservation, Notification, GuildNotification, DashboardFavorite, PriceAlert, GuildPriceAlert, GuildConfig, GuildWatchedGame, GuildPriceAlert, GuildPriceChangePreference, GuildPriceChangeNotification
from app.repository import stats
from app.outbox import diagnose_outbox_guild, diagnose_discord_connection, diagnose_channel_permissions, summarize_channel_permission_history
from app.discord_bot import bot

router = APIRouter()


def money(cents):
    return f"R$ {int(cents or 0) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


LOGIN_ATTEMPT_LIMIT = 5
LOGIN_WINDOW_SECONDS = 15 * 60
_login_attempts: dict[str, list[float]] = defaultdict(list)


def login_retry_after(client_key: str, now: float | None = None) -> int:
    """Seconds remaining before another login attempt is accepted."""
    current = time.monotonic() if now is None else now
    attempts = [stamp for stamp in _login_attempts.get(client_key, []) if current - stamp < LOGIN_WINDOW_SECONDS]
    if attempts:
        _login_attempts[client_key] = attempts
    else:
        _login_attempts.pop(client_key, None)
    if len(attempts) < LOGIN_ATTEMPT_LIMIT:
        return 0
    return max(1, int(LOGIN_WINDOW_SECONDS - (current - attempts[0])))


def record_login_failure(client_key: str, now: float | None = None) -> None:
    current = time.monotonic() if now is None else now
    login_retry_after(client_key, current)
    _login_attempts[client_key].append(current)
    # Bound memory if many distinct clients reach the login endpoint.
    if len(_login_attempts) > 1024:
        oldest = sorted(_login_attempts, key=lambda key: _login_attempts[key][-1] if _login_attempts[key] else current)
        for key in oldest[:len(_login_attempts) - 1024]:
            _login_attempts.pop(key, None)


def clear_login_failures(client_key: str) -> None:
    _login_attempts.pop(client_key, None)


def auth(request):
    return request.session.get("authenticated") is True


def shell(title, body):
    return f"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#101820">
<title>{escape(title)} · Steam Deals</title>
<style>
:root{{--bg:#101820;--panel:#182630;--panel2:#1d303d;--line:#2c4351;--text:#e8f0f5;--muted:#91a6b3;--blue:#66c0f4;--green:#9bdc5b;--red:#ff7272}}
*{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(ellipse at 50% -20%,#24465b 0,transparent 48%),var(--bg);color:var(--text);font:14px Inter,system-ui,Segoe UI,Arial}}
a{{color:var(--blue);text-decoration:none}}a:hover{{text-decoration:underline}}
.layout{{max-width:1440px;margin:auto;padding:26px 28px 60px}}header{{display:flex;justify-content:space-between;align-items:center;margin-bottom:28px;gap:18px}}
.brand{{font-size:21px;font-weight:850;letter-spacing:-.5px}}.brand b{{color:var(--blue)}}.sub{{color:var(--muted);font-size:12px;margin-top:4px}}
.nav{{display:flex;gap:8px;flex-wrap:wrap}}.nav a,.btn{{padding:9px 13px;border:1px solid var(--line);border-radius:9px;color:var(--text);background:#182630}}
.nav a.active,.btn.primary{{background:#1b5878;border-color:#287ba4}}h1{{font-size:27px;margin:0 0 5px;letter-spacing:-.7px}}h2{{font-size:18px;margin:0 0 16px}}.muted{{color:var(--muted)}}
.stats{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:22px 0}}.panel,.stat{{background:linear-gradient(145deg,#1b2b36,#17242e);border:1px solid var(--line);border-radius:13px;padding:17px}}
.stat small{{color:var(--muted)}}.stat strong{{display:block;font-size:27px;margin-top:8px;letter-spacing:-.7px}}
.section-head{{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:28px 0 14px}}
.filters{{display:flex;gap:9px;flex-wrap:wrap;margin:15px 0}}input,select{{background:#101c25;border:1px solid var(--line);border-radius:8px;color:var(--text);padding:10px;min-width:110px}}
input[type=search]{{min-width:220px;flex:1}}button{{cursor:pointer}}.btn{{cursor:pointer}}
.table-wrap{{overflow:auto;border:1px solid var(--line);border-radius:12px;background:#172630}}
table{{width:100%;border-collapse:collapse;min-width:720px}}th,td{{padding:12px 14px;text-align:left;border-bottom:1px solid #2a3d49}}th{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.7px;background:#1b2d38}}tr:last-child td{{border-bottom:0}}
.game{{display:flex;align-items:center;gap:12px;min-width:240px}}.game img{{width:92px;height:43px;object-fit:cover;border-radius:5px;background:#253946}}.game-name{{font-weight:700;color:var(--text)}}.discount{{color:var(--green);font-weight:800}}.price{{font-size:16px;font-weight:800}}.old{{color:var(--muted);text-decoration:line-through;font-size:12px}}.empty{{padding:30px;text-align:center;color:var(--muted)}}
.grid2{{display:grid;grid-template-columns:1.3fr 1fr;gap:14px}}.history-list{{display:grid;gap:8px}}.history-row{{display:flex;justify-content:space-between;border-bottom:1px solid var(--line);padding:9px 0}}
.login{{max-width:420px;margin:12vh auto}}.login input{{width:100%}}.foot{{color:var(--muted);font-size:12px;margin-top:24px}}
@media(max-width:850px){{.stats{{grid-template-columns:repeat(2,1fr)}}.grid2{{grid-template-columns:1fr}}}}
@media(max-width:560px){{.layout{{padding:18px 13px 40px}}header{{align-items:flex-start;flex-direction:column}}.stats{{gap:8px}}.stat{{padding:13px}}.stat strong{{font-size:22px}}h1{{font-size:23px}}}}
</style></head><body><main class="layout">{body}</main></body></html>"""


def header(active="overview"):
    links = [("/", "Visão geral", "overview"), ("/offers", "Ofertas", "offers"), ("/calendar", "Calendário", "calendar"), ("/games", "Jogos", "games"), ("/favorites", "★ Favoritos", "favorites"), ("/alerts", "◉ Alertas", "alerts"), ("/insights", "◈ Inteligência", "insights"), ("/watchlist", "◎ Monitoramento", "watchlist"), ("/notifications", "♧ Notificações", "notifications"), ("/servers", "▦ Servidores", "servers"), ("/health", "♥ Saúde", "health"), ("/operations", "▤ Logs", "operations"), ("/admin-alerts", "⚠ Alertas admin", "admin-alerts"), ("/outbox", "▤ Outbox", "outbox")]
    nav = "".join(f'<a class="{"active" if key == active else ""}" href="{url}">{label}</a>' for url, label, key in links)
    return f'<header><div><div class="brand">🎮 STEAM <b>DEALS</b></div><div class="sub">Painel de ofertas · Região Brasil</div></div><nav class="nav">{nav}<form method="post" action="/logout" style="display:inline"><button class="btn" type="submit">Sair</button></form></nav></header>'


def login_html(message=""):
    return shell("Login", f'<section class="panel login"><div class="brand">🎮 STEAM <b>DEALS</b></div><h1 style="margin-top:24px">Entrar no painel</h1><p class="muted">Acesso administrativo do bot.</p>{message}<form method="post" action="/login"><p><input name="username" placeholder="Usuário" required></p><p><input name="password" type="password" placeholder="Senha" required></p><button class="btn primary" style="width:100%">Entrar</button></form></section>')


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if auth(request):
        return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    return HTMLResponse(login_html())


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    client_key = request.client.host if request.client else "unknown"
    retry_after = login_retry_after(client_key)
    if retry_after:
        return HTMLResponse(
            login_html('<p style="color:#ff7272">Muitas tentativas. Aguarde antes de tentar novamente.</p>'),
            status_code=429, headers={"Retry-After": str(retry_after)},
        )
    valid_username = hmac.compare_digest(username.encode("utf-8"), settings.dashboard_username.encode("utf-8"))
    valid_password = bool(settings.dashboard_password) and hmac.compare_digest(password.encode("utf-8"), settings.dashboard_password.encode("utf-8"))
    if valid_username and valid_password:
        clear_login_failures(client_key)
        request.session.clear()
        request.session["authenticated"] = True
        return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    record_login_failure(client_key)
    return HTMLResponse(login_html('<p style="color:#ff7272">Credenciais inválidas.</p>'), status_code=401)


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    body = header() + """
<section><h1>Visão geral</h1><div class="muted">Acompanhe as ofertas que o scanner registrou na Steam.</div></section>
<div class="stats" id="stats"><div class="stat"><small>Jogos catalogados</small><strong>—</strong></div><div class="stat"><small>Observações de ofertas</small><strong>—</strong></div><div class="stat"><small>Alertas enviados</small><strong>—</strong></div><div class="stat"><small>Ofertas com desconto</small><strong>—</strong></div></div>
<div class="section-head"><div><h2>Próxima grande promoção</h2><div class="muted">Datas oficiais anunciadas pela Steam</div></div><a class="btn" href="/calendar">Calendário completo →</a></div><div class="panel" id="next-sale">Carregando calendário…</div>
<div class="section-head"><div><h2>Ofertas recentes</h2><div class="muted">Últimos preços identificados pelo monitoramento</div></div><a class="btn" href="/offers">Ver todas as ofertas →</a></div>
<div class="table-wrap"><table><thead><tr><th>Jogo</th><th>Desconto</th><th>Preço atual</th><th>Preço original</th><th>Observado em</th></tr></thead><tbody id="recent"><tr><td colspan="5" class="empty">Carregando ofertas…</td></tr></tbody></table></div>
<div class="foot">Os dados de histórico representam observações feitas pelo bot desde sua instalação, não o histórico completo da Steam.</div>
<script>
const fmt=v=>'R$ '+(Number(v||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function row(x){return '<tr><td><div class="game"><img loading="lazy" src="'+esc(x.image||'')+'" alt=""><div><a class="game-name" href="/game/'+x.app_id+'">'+esc(x.name)+'</a><div class="muted">AppID '+x.app_id+'</div></div></div></td><td class="discount">'+(x.discount||0)+'%'+(x.is_free?' · GRÁTIS':'')+'</td><td class="price">'+fmt(x.final_cents)+'</td><td><span class="old">'+fmt(x.original_cents)+'</span></td><td class="muted">'+esc(x.observed_at)+'</td></tr>'}
Promise.all([fetch('/api/summary'),fetch('/api/offers?limit=12'),fetch('/api/sales')]).then(async r=>[await r[0].json(),await r[1].json(),await r[2].json()]).then(([s,o,cal])=>{
document.querySelector('#stats').innerHTML=[['Jogos catalogados',s.games],['Observações de ofertas',s.offers],['Alertas enviados',s.notifications],['Ofertas com desconto',s.discounted]].map(x=>'<div class="stat"><small>'+x[0]+'</small><strong>'+Number(x[1]).toLocaleString('pt-BR')+'</strong></div>').join('');
document.querySelector('#recent').innerHTML=o.items.length?o.items.map(row).join(''):'<tr><td colspan="5" class="empty">Nenhuma oferta registrada ainda.</td></tr>';
const next=cal.events.find(e=>e.status==='upcoming');document.querySelector('#next-sale').innerHTML=next?'<h2>'+esc(next.name)+'</h2><p class="muted">'+esc(next.start_label)+' – '+esc(next.end_label)+'</p><strong style="font-size:24px;color:var(--green)">'+next.days_until+' dias</strong><div class="muted">até começar · data de Brasília</div><a href="/calendar">Ver todos os eventos →</a>':'<span class="muted">Nenhuma promoção futura com data confirmada.</span>';
}).catch(()=>document.querySelector('#recent').innerHTML='<tr><td colspan="5" class="empty">Não foi possível carregar os dados.</td></tr>');
</script>"""
    return HTMLResponse(shell("Visão geral", body))


@router.get("/offers", response_class=HTMLResponse)
async def offers_page(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    body = header("offers") + """
<section><h1>Explorar ofertas</h1><div class="muted">Filtre o que o monitoramento já encontrou.</div></section>
<div class="filters"><input id="q" type="search" placeholder="Buscar jogo pelo nome ou AppID"><input id="min_discount" type="number" min="0" max="100" placeholder="Desconto mín. %"><input id="max_price" type="number" min="0" step=".01" placeholder="Preço máx. R$"><select id="kind"><option value="all">Todos os tipos</option><option value="discount">Com desconto</option><option value="free">Gratuitos</option></select><select id="sort"><option value="recent">Mais recentes</option><option value="discount">Maior desconto</option><option value="price">Menor preço atual</option><option value="observed_low">Menor preço observado</option></select><label class="muted"><input id="favorites_only" type="checkbox"> Só favoritos</label><button class="btn primary" id="apply">Filtrar</button></div>
<div class="muted" id="count"></div><div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Jogo</th><th>Desconto</th><th>Preço atual</th><th>Menor observado</th><th>Favorito</th><th>Observado em</th></tr></thead><tbody id="results"><tr><td colspan="6" class="empty">Carregando…</td></tr></tbody></table></div>
<div class="foot">A listagem exibe registros observados pelo bot; a cobertura não representa necessariamente todo o catálogo da Steam.</div>
<script>
const fmt=v=>'R$ '+(Number(v||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function row(x){return '<tr><td><div class="game"><img loading="lazy" src="'+esc(x.image||'')+'" alt=""><div><a class="game-name" href="/game/'+x.app_id+'">'+esc(x.name)+'</a><div class="muted">AppID '+x.app_id+'</div></div></div></td><td class="discount">'+(x.discount||0)+'%'+(x.is_free?' · GRÁTIS':'')+'</td><td class="price">'+fmt(x.final_cents)+(x.is_observed_low?' <span title="Menor preço observado pelo bot">◆</span>':'')+'</td><td>'+ (x.min_observed_cents===null?'—':fmt(x.min_observed_cents))+'</td><td><button class="btn favorite-toggle" data-id="'+x.app_id+'" data-fav="'+(x.is_favorite?'1':'0')+'">'+(x.is_favorite?'★':'☆')+'</button></td><td class="muted">'+esc(x.observed_at)+'</td></tr>'}
async function load(){const p=new URLSearchParams();p.set('limit','100');p.set('sort',document.querySelector('#sort').value);p.set('q',document.querySelector('#q').value);p.set('min_discount',document.querySelector('#min_discount').value);p.set('max_price',document.querySelector('#max_price').value);p.set('kind',document.querySelector('#kind').value);p.set('favorites_only',document.querySelector('#favorites_only').checked?'true':'false');const r=await fetch('/api/offers?'+p);if(!r.ok)throw new Error();const d=await r.json();document.querySelector('#count').textContent=d.total+' ofertas encontradas (máximo de 100 exibidas)';document.querySelector('#results').innerHTML=d.items.length?d.items.map(row).join(''):'<tr><td colspan="6" class="empty">Nenhuma oferta com esses filtros.</td></tr>'}
document.querySelector('#apply').addEventListener('click',()=>load().catch(()=>{}));document.querySelector('#q').addEventListener('keydown',e=>{if(e.key==='Enter')load().catch(()=>{})});document.querySelector('#favorites_only').addEventListener('change',()=>load().catch(()=>{}));document.querySelector('#results').addEventListener('click',async e=>{const b=e.target.closest('.favorite-toggle');if(!b)return;const method=b.dataset.fav==='1'?'DELETE':'POST';const r=await fetch('/api/favorites/'+b.dataset.id,{method});if(r.ok)load();});load().catch(()=>document.querySelector('#results').innerHTML='<tr><td colspan="6" class="empty">Erro ao carregar ofertas.</td></tr>');
</script>"""
    return HTMLResponse(shell("Ofertas", body))


@router.get("/games", response_class=HTMLResponse)
async def games_page(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    async with SessionLocal() as session:
        total = await session.scalar(select(func.count(Game.app_id))) or 0
        result = await session.execute(select(Game).order_by(Game.name).limit(300))
        games = result.scalars().all()
    rows = "".join(f'<tr><td><a href="{escape(g.store_url)}" target="_blank" rel="noopener">{escape(g.name)}</a></td><td class="muted">{g.app_id}</td></tr>' for g in games)
    body = header("games") + f'<h1>Jogos catalogados</h1><p class="muted">{total} jogos no banco · exibindo até 300</p><div class="table-wrap"><table><thead><tr><th>Nome</th><th>AppID</th></tr></thead><tbody>{rows or "<tr><td colspan=2 class=empty>Nenhum jogo catalogado.</td></tr>"}</tbody></table></div>'
    return HTMLResponse(shell("Jogos", body))


@router.get("/api/summary")
async def api_summary(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        data = await stats(session)
        discounted = await session.scalar(select(func.count(Offer.id)).where(Offer.discount_percent > 0)) or 0
    return {"games": data["games"], "offers": data["offers"], "notifications": data["notifications"], "discounted": discounted}


@router.get("/api/offers")
async def api_offers(
    request: Request,
    q: str = "",
    min_discount: int = Query(default=0, ge=0, le=100),
    max_price: float | None = Query(default=None, ge=0),
    kind: str = "all",
    sort: str = "recent",
    favorites_only: bool = False,
    limit: int = Query(default=40, ge=1, le=100),
):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    price_stats = (
        select(PriceObservation.app_id.label("app_id"),
               func.min(PriceObservation.final_cents).label("min_observed_cents"))
        .group_by(PriceObservation.app_id).subquery()
    )
    async with SessionLocal() as session:
        query = (
            select(Offer, Game, price_stats.c.min_observed_cents, DashboardFavorite.app_id)
            .join(Game, Game.app_id == Offer.app_id)
            .outerjoin(price_stats, price_stats.c.app_id == Game.app_id)
            .outerjoin(DashboardFavorite, DashboardFavorite.app_id == Game.app_id)
        )
        if q.strip():
            term = f"%{q.strip()[:100]}%"
            if q.strip().isdigit():
                query = query.where((Game.name.ilike(term)) | (Game.app_id == int(q.strip())))
            else:
                query = query.where(Game.name.ilike(term))
        if min_discount:
            query = query.where(Offer.discount_percent >= min_discount)
        if max_price is not None:
            query = query.where(Offer.final_cents <= int(max_price * 100))
        if kind == "discount":
            query = query.where(Offer.discount_percent > 0)
        elif kind == "free":
            query = query.where(Offer.is_free.is_(True))
        if favorites_only:
            query = query.where(DashboardFavorite.app_id.is_not(None))
        if sort == "discount":
            order = desc(Offer.discount_percent)
        elif sort == "price":
            order = asc(Offer.final_cents)
        elif sort == "observed_low":
            order = asc(price_stats.c.min_observed_cents).nulls_last()
        else:
            order = desc(Offer.observed_at)
        total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
        result = await session.execute(query.order_by(order, desc(Offer.observed_at)).limit(limit))
        rows = result.all()
    items = []
    for offer, game, min_observed, favorite_id in rows:
        observed = offer.observed_at
        if observed and observed.tzinfo is not None:
            observed = observed.astimezone(timezone.utc)
        items.append({
            "app_id": int(game.app_id), "name": game.name, "image": game.header_image,
            "url": game.store_url, "discount": offer.discount_percent,
            "final_cents": offer.final_cents, "original_cents": offer.original_cents,
            "is_free": offer.is_free, "is_historical_low": offer.is_historical_low,
            "min_observed_cents": int(min_observed) if min_observed is not None else None,
            "is_observed_low": min_observed is not None and offer.final_cents <= min_observed,
            "is_favorite": favorite_id is not None,
            "observed_at": observed.strftime("%d/%m/%Y %H:%M UTC") if observed else "",
        })
    return {"total": total, "items": items}


@router.get("/api/history/{app_id}")
async def api_history(request: Request, app_id: int):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        result = await session.execute(
            select(PriceObservation).where(PriceObservation.app_id == app_id)
            .order_by(PriceObservation.observed_at.asc()).limit(500)
        )
        observations = result.scalars().all()
    return {"app_id": app_id, "observations": [
        {"final_cents": x.final_cents, "original_cents": x.original_cents,
         "observed_at": x.observed_at.isoformat() if x.observed_at else None}
        for x in observations
    ]}


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/servers", response_class=HTMLResponse)
async def servers_page(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    body = header("servers") + """
<section><h1>Administração de servidores</h1>
<div class="muted">Visão consolidada da configuração multi-servidor do Discord. Cada servidor mantém seus próprios canais, jogos monitorados e preferências.</div></section>
<div class="stats" id="server-stats">
<div class="stat"><small>Servidores configurados</small><strong>—</strong></div>
<div class="stat"><small>Com notificações ativas</small><strong>—</strong></div>
<div class="stat"><small>Jogos monitorados</small><strong>—</strong></div>
<div class="stat"><small>Alertas de preço ativos</small><strong>—</strong></div></div>
<div class="section-head"><div><h2>Servidores conectados</h2><div class="muted">Controle as notificações gerais sem afetar a configuração dos demais servidores.</div></div><button class="btn" id="refresh">Atualizar</button></div>
<div id="server-list" class="grid2"><div class="panel empty">Carregando servidores…</div></div>
<div class="foot">Os nomes dos servidores não são armazenados no banco; a identificação usa o ID do Discord. O painel não altera configurações de canal ou filtros.</div>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=n=>Number(n||0).toLocaleString('pt-BR');
async function load(){
 const r=await fetch('/api/servers');if(!r.ok)throw Error('Falha ao consultar servidores');
 const d=await r.json();
 document.querySelector('#server-stats').innerHTML=[
 ['Servidores configurados',d.summary.total],
 ['Com notificações ativas',d.summary.enabled],
 ['Jogos monitorados',d.summary.watched_games],
 ['Alertas de preço ativos',d.summary.active_price_alerts]
 ].map(x=>'<div class="stat"><small>'+x[0]+'</small><strong>'+num(x[1])+'</strong></div>').join('');
 document.querySelector('#server-list').innerHTML=d.items.length?d.items.map(s=>'<article class="panel">'+
 '<div style="display:flex;justify-content:space-between;gap:12px;align-items:flex-start"><div><div class="muted">DISCORD GUILD ID</div><h2 style="margin:4px 0 8px">'+esc(s.guild_id)+'</h2><div class="muted">Canal: <code>'+esc(s.channel_id)+'</code></div></div>'+
 '<span class="badge" style="padding:6px 9px;border-radius:8px;border:1px solid var(--line);color:'+(s.notifications_enabled?'var(--green)':'var(--red)')+'">'+(s.notifications_enabled?'Ativo':'Pausado')+'</span></div>'+
 '<div class="stats" style="grid-template-columns:repeat(2,minmax(0,1fr));margin:16px 0 10px">'+
 [['Jogos acompanhados',s.watched_games],['Alertas preço ativos',s.active_price_alerts],['Alertas preço atingidos',s.triggered_price_alerts],['Promoções enviadas',s.promotion_notifications],['Variações enviadas',s.price_change_notifications]].map(x=>'<div class="stat"><small>'+x[0]+'</small><strong style="font-size:20px">'+num(x[1])+'</strong></div>').join('')+
 '</div><div class="muted" style="font-size:12px;margin-bottom:12px">Desconto mínimo: '+s.min_discount_percent+'% · Jogos gratuitos: '+(s.notify_free_games?'Sim':'Não')+
 ' · Quedas: '+(s.notify_drops?'Sim':'Não')+' · Novos mínimos: '+(s.notify_new_lows?'Sim':'Não')+' · Aumentos: '+(s.notify_rises?'Sim':'Não')+' · Variação mínima: '+s.min_change_percent+'%</div>'+
 '<button class="btn '+(s.notifications_enabled?'':'primary')+'" data-guild="'+esc(s.guild_id)+'" data-enabled="'+(s.notifications_enabled?'1':'0')+'">'+(s.notifications_enabled?'Pausar notificações':'Retomar notificações')+'</button></article>').join(''):'<div class="panel empty">Nenhum servidor configurado. Use /configurar_canal em um servidor Discord para conectá-lo.</div>';
}
document.querySelector('#refresh').addEventListener('click',()=>load().catch(showError));
document.querySelector('#server-list').addEventListener('click',async e=>{
 const b=e.target.closest('[data-guild]');if(!b)return;
 b.disabled=true;
 try{const r=await fetch('/api/servers/'+b.dataset.guild+'/notifications',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:b.dataset.enabled!=='1'})});if(!r.ok)throw Error();await load()}catch(_){showError()}finally{b.disabled=false}
});
async function loadChannelPermissionHistory(){
 const target=document.querySelector('#channel-permission-history');
 const response=await fetch('/api/outbox/channel-permission-history');
 if(!response.ok)throw Error();
 const data=await response.json();
 target.innerHTML=data.incidents.length?data.incidents.map(x=>'<div class="panel"><div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap"><strong>Servidor '+esc(x.guild_id)+' · Canal '+esc(x.channel_id)+'</strong><strong>'+(x.status==='ongoing'?'Indisponibilidade em andamento':'Recuperado')+'</strong></div><div class="muted" style="margin-top:6px">Início observado: '+date(x.started_at)+' · '+(x.ended_at?'Recuperação observada: '+date(x.ended_at):'Ainda sem recuperação registrada')+'</div><div>Duração observada: '+esc(formatDuration(x.duration_seconds))+'</div><div class="muted">Último estado: '+esc(x.last_failure_status||'')+(x.missing_permissions?' · Permissões: '+esc(x.missing_permissions):'')+'</div></div>').join(''):'<div class="empty">Nenhum incidente registrado. O histórico será formado após as verificações manuais.</div>';
}
function formatDuration(seconds){
 const s=Math.max(0,Number(seconds)||0),days=Math.floor(s/86400),hours=Math.floor(s%86400/3600),minutes=Math.floor(s%3600/60);
 return (days?days+'d ':'')+(hours?hours+'h ':'')+minutes+'min';
}
function showError(){document.querySelector('#server-list').innerHTML='<div class="panel empty">Não foi possível carregar ou atualizar os servidores. Tente novamente.</div>'}
load().catch(showError);
loadChannelPermissionHistory().catch(()=>{});
</script>"""
    return HTMLResponse(shell("Servidores", body))


@router.get("/api/servers")
async def api_servers(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        configs = (await session.execute(select(GuildConfig).order_by(GuildConfig.guild_id))).scalars().all()
        items = []
        total_watched = total_active_alerts = enabled = 0
        for config in configs:
            guild_id = config.guild_id
            watched = await session.scalar(select(func.count(GuildWatchedGame.id)).where(
                GuildWatchedGame.guild_id == guild_id
            )) or 0
            active_alerts = await session.scalar(select(func.count(GuildPriceAlert.id)).where(
                GuildPriceAlert.guild_id == guild_id,
                GuildPriceAlert.enabled.is_(True),
                GuildPriceAlert.triggered_at.is_(None),
            )) or 0
            triggered_alerts = await session.scalar(select(func.count(GuildPriceAlert.id)).where(
                GuildPriceAlert.guild_id == guild_id,
                GuildPriceAlert.triggered_at.is_not(None),
            )) or 0
            promotions = await session.scalar(select(func.count(GuildNotification.id)).where(
                GuildNotification.guild_id == guild_id
            )) or 0
            price_changes = await session.scalar(select(func.count(GuildPriceChangeNotification.id)).where(
                GuildPriceChangeNotification.guild_id == guild_id
            )) or 0
            preference = await session.get(GuildPriceChangePreference, guild_id)
            total_watched += watched
            total_active_alerts += active_alerts
            enabled += int(config.notifications_enabled)
            items.append({
                "guild_id": str(guild_id), "channel_id": str(config.channel_id),
                "notifications_enabled": config.notifications_enabled,
                "min_discount_percent": config.min_discount_percent,
                "notify_free_games": config.notify_free_games,
                "watched_games": watched, "active_price_alerts": active_alerts,
                "triggered_price_alerts": triggered_alerts,
                "promotion_notifications": promotions,
                "price_change_notifications": price_changes,
                "notify_drops": preference.notify_drops if preference else True,
                "notify_new_lows": preference.notify_new_lows if preference else True,
                "notify_rises": preference.notify_rises if preference else False,
                "min_change_percent": preference.min_change_percent if preference else 1.0,
            })
    return {
        "summary": {"total": len(items), "enabled": enabled,
                    "watched_games": total_watched, "active_price_alerts": total_active_alerts},
        "items": items,
    }


@router.post("/api/servers/{guild_id}/notifications")
async def api_set_server_notifications(request: Request, guild_id: int):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        payload = await request.json()
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            return JSONResponse({"error": "enabled must be a boolean"}, status_code=400)
    except Exception:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    async with SessionLocal() as session:
        config = await session.get(GuildConfig, guild_id)
        if config is None:
            return JSONResponse({"error": "server not found"}, status_code=404)
        config.notifications_enabled = enabled
        await session.commit()
    return {"ok": True, "guild_id": str(guild_id), "notifications_enabled": enabled}



@router.get("/outbox", response_class=HTMLResponse)
async def outbox_page(request: Request):
    if not auth(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    body = header("outbox") + """
<section><h1>Fila de entrega Discord</h1><div class="muted">Acompanhe mensagens pendentes, enviadas e isoladas após falhas repetidas.</div></section>
<div class="stats" id="outbox-stats"><div class="stat"><small>Pendentes</small><strong>—</strong></div><div class="stat"><small>Enviadas</small><strong>—</strong></div><div class="stat"><small>Problemáticas</small><strong>—</strong></div><div class="stat"><small>Máximo de tentativas</small><strong>8</strong></div></div>
<section><h2>Desempenho dos últimos 30 dias</h2><div class="muted" id="delivery-window">Métricas das tentativas concluídas.</div><div class="table-wrap"><table><thead><tr><th>Servidor</th><th>Tentativas</th><th>Entregues</th><th>Falhas</th><th>Sucesso</th><th>Tempo médio</th></tr></thead><tbody id="guild-metrics"><tr><td colspan="6" class="empty">Carregando métricas…</td></tr></tbody></table></div></section>
<section><h2>Conectividade global do Discord</h2><div id="discord-connection" class="panel">Verificando conexão…</div></section>
<section><div class="section-head"><div><h2>Verificação ao vivo de permissões por canal</h2><div class="muted">Consulta somente leitura: Visualizar canal, Enviar mensagens e Incorporar links. Não altera permissões.</div></div><button class="btn" id="check-permissions">Verificar canais agora</button></div><div id="channel-permissions" class="history-list"><div class="empty">Clique em “Verificar canais agora” para iniciar a verificação.</div></div></section>
<section><h2>Histórico de disponibilidade dos canais</h2><div class="muted">Incidentes delimitados pela primeira verificação com falha e pela primeira verificação posterior bem-sucedida. Duração estimada entre verificações, não contínua.</div><div id="channel-permission-history" class="history-list"><div class="empty">Execute uma verificação para começar a formar o histórico.</div></div></section>\n<section><div class="section-head"><div><h2>Diagnóstico por servidor</h2><div class="muted">Sinais inferidos das falhas registradas nos últimos 30 dias; não é uma verificação ao vivo das permissões.</div></div></div><div id="outbox-diagnostics" class="history-list"><div class="empty">Carregando diagnósticos…</div></div></section>
<div class="section-head"><div><h2>Mensagens recentes</h2><div class="muted">Falhas exibem apenas a classe do erro; nenhum conteúdo sensível é mostrado.</div></div><button class="btn" id="refresh">Atualizar</button></div>
<div class="table-wrap"><table><thead><tr><th>Mensagem</th><th>Destino</th><th>Status</th><th>Tentativas</th><th>Última falha</th><th>Próxima tentativa</th><th>Ação</th></tr></thead><tbody id="outbox-rows"><tr><td colspan="7" class="empty">Carregando…</td></tr></tbody></table></div>
<div class="foot">Backoff exponencial a partir de 1 minuto, com teto de 6 horas e jitter. Erros permanentes ou 8 tentativas sem sucesso são movidos para Problemáticas. Reprocessar uma mensagem reinicia o contador.</div>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date=s=>s?new Date(s).toLocaleString('pt-BR'):'—';
async function load(){
 const r=await fetch('/api/outbox');if(!r.ok)throw Error();
 const d=await r.json();
 const dr=await fetch('/api/outbox/diagnostics');if(!dr.ok)throw Error();
 const diagnosticData=await dr.json();
  d.diagnostics=diagnosticData.diagnostics||[];
  const dc=diagnosticData.discord_connection||{};
  document.querySelector('#discord-connection').innerHTML='<strong>'+esc(dc.label||'Estado desconhecido')+'</strong><div class="muted" style="margin-top:6px">'+esc(dc.detail||'')+'</div><div class="muted">Latência: '+(dc.latency_ms==null?'—':esc(dc.latency_ms+' ms'))+' · Servidores conectados: '+esc(dc.guild_count??0)+'</div>';
 const permissionButton=document.querySelector('#check-permissions');
  if(permissionButton && !permissionButton.dataset.bound){permissionButton.dataset.bound='1';permissionButton.addEventListener('click',checkChannelPermissions);}
  document.querySelector('#delivery-window').textContent=d.metrics.window_label+' · '+d.metrics.attempts+' tentativas concluídas · '+d.metrics.success_rate+'% de sucesso · '+d.metrics.avg_duration_ms+' ms de duração média';
 document.querySelector('#guild-metrics').innerHTML=d.by_guild.length?d.by_guild.map(x=>'<tr><td>'+esc(x.guild_id===0?'Canal global':'Servidor '+x.guild_id)+'</td><td>'+x.attempts+'</td><td>'+x.successes+'</td><td>'+x.failures+'</td><td>'+x.success_rate+'%</td><td>'+x.avg_duration_ms+' ms</td></tr>').join(''):'<tr><td colspan="6" class="empty">Ainda não há tentativas concluídas no período.</td></tr>';
 document.querySelector('#outbox-diagnostics').innerHTML=d.diagnostics.length?d.diagnostics.map(x=>'<div class="panel"><div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap"><strong>'+esc(x.guild_id===0?'Canal global':'Servidor '+x.guild_id)+'</strong><strong>'+esc(x.label)+'</strong></div><div class="muted" style="margin:6px 0">'+esc(x.diagnosis)+'</div><div>'+esc(x.recommendation)+'</div><div class="muted" style="margin-top:8px">Pendentes: '+x.pending+' · Problemáticas: '+x.dead+' · Falhas (30 dias): '+x.failures+' · Canal(is): '+esc(x.channel_ids.join(', ')||'—')+'</div><div class="muted">Evidências: '+esc(Object.entries(x.error_counts).map(([k,v])=>k+' ('+v+')').join(', ')||'sem classe de erro')+'</div></div>').join(''):'<div class="empty">Nenhuma falha recente exige diagnóstico.</div>';
 document.querySelector('#outbox-stats').innerHTML=[['Pendentes',d.summary.pending],['Enviadas',d.summary.sent],['Problemáticas',d.summary.dead],['Máximo de tentativas',8]].map(x=>'<div class="stat"><small>'+x[0]+'</small><strong>'+x[1]+'</strong></div>').join('');
 document.querySelector('#outbox-rows').innerHTML=d.items.length?d.items.map(x=>'<tr><td><strong>'+esc(x.title)+'</strong><div class="muted">#'+x.id+' · '+esc(x.dedupe_key)+'</div></td><td>'+esc(x.guild_id===0?'Canal global':'Servidor '+x.guild_id)+'<div class="muted">Canal '+esc(x.channel_id)+'</div></td><td>'+esc(x.status)+'</td><td>'+x.attempts+'</td><td>'+esc(x.last_error||'—')+'</td><td>'+date(x.next_attempt_at)+'</td><td>'+(x.status==='dead'?'<button class="btn primary" data-retry="'+x.id+'">Reprocessar</button>':'—')+'</td></tr>').join(''):'<tr><td colspan="7" class="empty">Nenhuma mensagem na fila.</td></tr>';
}
document.querySelector('#refresh').addEventListener('click',()=>load().catch(showError));
document.querySelector('#outbox-rows').addEventListener('click',async e=>{
 const b=e.target.closest('[data-retry]');if(!b)return;b.disabled=true;
 try{const r=await fetch('/api/outbox/'+b.dataset.retry+'/retry',{method:'POST'});if(!r.ok)throw Error();await load()}catch(_){showError()}finally{b.disabled=false}
});
async function checkChannelPermissions(){
 const button=document.querySelector('#check-permissions'), target=document.querySelector('#channel-permissions');
 button.disabled=true;button.textContent='Verificando…';target.innerHTML='<div class="empty">Consultando permissões efetivas dos canais configurados…</div>';
 try{
  const response=await fetch('/api/outbox/channel-permissions');
  if(!response.ok)throw Error();
  const data=await response.json();
   await loadChannelPermissionHistory();
  target.innerHTML='<div class="muted">'+esc(data.checked_at?new Date(data.checked_at).toLocaleString('pt-BR'):'')+' · '+esc(data.checked)+' canais verificados</div>'+
   (data.results.length?data.results.map(x=>'<div class="panel"><div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap"><strong>Servidor '+esc(x.guild_id)+'</strong><strong>'+esc(x.label)+'</strong></div><div class="muted" style="margin:6px 0">Canal '+esc(x.channel_id)+' · '+esc(x.channel_name||'')+'</div><div>'+esc(x.detail||'')+'</div><div class="muted" style="margin-top:6px">'+(x.missing?.length?'Permissões ausentes: '+esc(x.missing.join(', ')):'Permissões necessárias disponíveis')+'</div></div>').join(''):'<div class="empty">Nenhum servidor configurado para verificação.</div>');
 }catch(_){target.innerHTML='<div class="empty">Não foi possível verificar os canais. Confirme se o bot está conectado e tente novamente.</div>'}
 finally{button.disabled=false;button.textContent='Verificar canais agora'}
}
function showError(){document.querySelector('#outbox-rows').innerHTML='<tr><td colspan="7" class="empty">Não foi possível consultar a Outbox. Atualize a página.</td></tr>'}
load().catch(showError);
</script>"""
    return HTMLResponse(shell("Outbox", body))


@router.get("/api/outbox")
async def api_outbox(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        counts = {}
        for status in ("pending", "sent", "dead"):
            counts[status] = await session.scalar(
                select(func.count(DiscordOutbox.id)).where(DiscordOutbox.status == status)
            ) or 0
        cutoff = utcnow() - __import__("datetime").timedelta(days=30)
        attempts = (await session.execute(
            select(DiscordOutboxAttempt).where(DiscordOutboxAttempt.attempted_at >= cutoff)
        )).scalars().all()
        rows = (await session.execute(
            select(DiscordOutbox, DiscordOutboxState)
            .outerjoin(DiscordOutboxState, DiscordOutboxState.outbox_id == DiscordOutbox.id)
            .order_by(desc(DiscordOutbox.created_at), desc(DiscordOutbox.id)).limit(100)
        )).all()
    items = []
    for row, state in rows:
        try:
            payload = __import__("json").loads(row.payload)
            title = str(payload.get("title") or "Mensagem Discord")[:256]
        except Exception:
            title = "Payload inválido"
        items.append({
            "id": row.id, "dedupe_key": row.dedupe_key,
            "guild_id": row.guild_id, "channel_id": row.channel_id,
            "status": row.status, "attempts": row.attempts,
            "last_error": row.last_error,
            "next_attempt_at": state.next_attempt_at.isoformat() if state and state.next_attempt_at else None,
            "title": title,
        })
    total_attempts = len(attempts)
    successes = sum(1 for attempt in attempts if attempt.outcome == "success")
    failures = sum(1 for attempt in attempts if attempt.outcome == "failure")
    avg_duration = round(sum(a.duration_ms for a in attempts) / total_attempts) if total_attempts else 0
    grouped = {}
    for attempt in attempts:
        group = grouped.setdefault(attempt.guild_id, {"guild_id": attempt.guild_id, "attempts": 0, "successes": 0, "failures": 0, "duration_total": 0})
        group["attempts"] += 1
        group["duration_total"] += attempt.duration_ms
        if attempt.outcome == "success":
            group["successes"] += 1
        elif attempt.outcome == "failure":
            group["failures"] += 1
    by_guild = []
    for group in grouped.values():
        group["success_rate"] = round(group["successes"] / group["attempts"] * 100, 1) if group["attempts"] else 0
        group["avg_duration_ms"] = round(group["duration_total"] / group["attempts"]) if group["attempts"] else 0
        del group["duration_total"]
        by_guild.append(group)
    by_guild.sort(key=lambda x: x["attempts"], reverse=True)
    return {
        "summary": counts, "items": items, "by_guild": by_guild,
        "metrics": {
            "window_label": "Últimos 30 dias",
            "attempts": total_attempts, "successes": successes, "failures": failures,
            "success_rate": round(successes / total_attempts * 100, 1) if total_attempts else 0,
            "avg_duration_ms": avg_duration,
        },
    }


@router.get("/api/outbox/diagnostics")
async def api_outbox_diagnostics(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    cutoff = utcnow() - __import__("datetime").timedelta(days=30)
    async with SessionLocal() as session:
        attempts = (await session.execute(
            select(DiscordOutboxAttempt, DiscordOutbox.channel_id)
            .join(DiscordOutbox, DiscordOutbox.id == DiscordOutboxAttempt.outbox_id)
            .where(
                DiscordOutboxAttempt.attempted_at >= cutoff,
                DiscordOutboxAttempt.outcome == "failure",
            )
        )).all()
        statuses = (await session.execute(
            select(DiscordOutbox.guild_id, DiscordOutbox.channel_id, DiscordOutbox.status, func.count(DiscordOutbox.id))
            .where(DiscordOutbox.status.in_(("pending", "dead")))
            .group_by(DiscordOutbox.guild_id, DiscordOutbox.channel_id, DiscordOutbox.status)
        )).all()

    grouped = {}
    for attempt, channel_id in attempts:
        group = grouped.setdefault(attempt.guild_id, {"error_counts": {}, "failures": 0, "pending": 0, "dead": 0, "channel_ids": set()})
        error = attempt.error_class or "UnknownError"
        group["error_counts"][error] = group["error_counts"].get(error, 0) + 1
        group["failures"] += 1
        group["channel_ids"].add(str(channel_id))
    for guild_id, channel_id, status, count in statuses:
        group = grouped.setdefault(guild_id, {"error_counts": {}, "failures": 0, "pending": 0, "dead": 0, "channel_ids": set()})
        group[status] += int(count)
        group["channel_ids"].add(str(channel_id))

    diagnostics = []
    for guild_id, group in grouped.items():
        diagnosis = diagnose_outbox_guild(group["error_counts"], group["pending"], group["dead"])
        if diagnosis is None:
            continue
        diagnostics.append({
            "guild_id": guild_id, **diagnosis,
            "failures": group["failures"], "pending": group["pending"], "dead": group["dead"],
            "channel_ids": sorted(group["channel_ids"]),
            "error_counts": group["error_counts"],
        })
    severity_order = {"critical": 0, "warning": 1, "info": 2}
    diagnostics.sort(key=lambda item: (severity_order.get(item["severity"], 3), -item["failures"], -item["dead"]))
    connection = diagnose_discord_connection(
        token_configured=bool(settings.discord_token),
        is_ready=bot.is_ready(),
        latency_seconds=bot.latency if bot.is_ready() else None,
        guild_count=len(bot.guilds) if bot.is_ready() else 0,
    )
    return {"window_label": "Últimos 30 dias", "diagnostics": diagnostics, "discord_connection": connection}


@router.get("/api/outbox/channel-permissions")
async def api_outbox_channel_permissions(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    from datetime import datetime, timezone
    import discord

    if not settings.discord_token or not bot.is_ready() or bot.user is None:
        return {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "checked": 0,
            "results": [{
                "guild_id": None, "channel_id": None,
                "status": "discord_unavailable",
                "label": "Bot desconectado",
                "detail": "Conecte o bot ao Discord antes de verificar permissões por canal.",
                "missing": [],
            }],
        }

    async with SessionLocal() as session:
        configs = (await session.execute(
            select(GuildConfig).order_by(GuildConfig.guild_id)
        )).scalars().all()

    results = []
    for config in configs:
        item = {
            "guild_id": config.guild_id,
            "channel_id": config.channel_id,
            "channel_name": None,
            "status": "unknown",
            "label": "Não verificado",
            "detail": "",
            "missing": [],
        }
        try:
            channel = bot.get_channel(config.channel_id)
            if channel is None:
                channel = await bot.fetch_channel(config.channel_id)
            channel_guild = getattr(channel, "guild", None)
            if channel_guild is None or int(channel_guild.id) != int(config.guild_id):
                item.update({
                    "status": "wrong_destination",
                    "label": "Destino incompatível",
                    "detail": "O canal não pertence ao servidor associado à configuração.",
                })
            else:
                permissions = channel.permissions_for(bot.user)
                is_thread = isinstance(channel, discord.Thread)
                diagnosis = diagnose_channel_permissions(permissions, is_thread=is_thread)
                item.update(diagnosis)
                item["label"] = "Permissões suficientes" if diagnosis["status"] == "ok" else "Permissões ausentes"
                item["channel_name"] = str(getattr(channel, "name", ""))[:100]
                item["detail"] = (
                    "O bot pode visualizar o canal, enviar mensagens e incorporar links."
                    if diagnosis["status"] == "ok"
                    else "O envio de embeds pode falhar até que as permissões indicadas sejam concedidas."
                )
        except discord.Forbidden:
            item.update({
                "status": "forbidden", "label": "Acesso negado",
                "detail": "O Discord recusou a consulta ao canal. Verifique se o bot tem acesso ao servidor e ao canal.",
            })
        except discord.NotFound:
            item.update({
                "status": "not_found", "label": "Canal não encontrado",
                "detail": "O Discord não localizou o canal. Ele pode ter sido removido ou estar inacessível ao bot.",
            })
        except discord.HTTPException as exc:
            item.update({
                "status": "discord_error", "label": "Falha na consulta",
                "detail": f"O Discord retornou um erro HTTP {getattr(exc, 'status', 'desconhecido')}.",
            })
        except Exception:
            item.update({
                "status": "check_error", "label": "Erro na verificação",
                "detail": "Ocorreu uma falha inesperada ao consultar este destino.",
            })
        results.append(item)

    checked_at = datetime.now(timezone.utc)
    async with SessionLocal() as session:
        for item in results:
            if item.get("guild_id") is None or item.get("channel_id") is None:
                continue
            session.add(ChannelPermissionCheck(
                guild_id=item["guild_id"], channel_id=item["channel_id"],
                channel_name=item.get("channel_name"), status=item["status"],
                missing_permissions=", ".join(item.get("missing", [])),
                checked_at=checked_at,
            ))
        await session.commit()
    return {
        "checked_at": checked_at.isoformat(),
        "checked": len(results),
        "results": results,
    }


@router.get("/api/outbox/channel-permission-history")
async def api_outbox_channel_permission_history(request: Request):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    from datetime import datetime, timezone
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(ChannelPermissionCheck)
            .order_by(ChannelPermissionCheck.checked_at.desc(), ChannelPermissionCheck.id.desc())
            .limit(5000)
        )).scalars().all()
    records = [{
        "guild_id": row.guild_id, "channel_id": row.channel_id,
        "status": row.status, "checked_at": row.checked_at,
        "missing_permissions": row.missing_permissions,
    } for row in rows]
    incidents = summarize_channel_permission_history(records, datetime.now(timezone.utc))
    return {"incidents": incidents[:100], "snapshots": len(records)}


@router.post("/api/outbox/{outbox_id}/retry")
async def api_retry_outbox(request: Request, outbox_id: int):
    if not auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        row = await session.get(DiscordOutbox, outbox_id)
        if row is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        if row.status != "dead":
            return JSONResponse({"error": "only_dead_items_can_be_retried"}, status_code=409)
        state = await session.get(DiscordOutboxState, row.id)
        if state is None:
            state = DiscordOutboxState(outbox_id=row.id)
            session.add(state)
        row.status = "pending"
        row.attempts = 0
        row.last_error = None
        state.dead_at = None
        state.last_attempt_at = None
        state.next_attempt_at = utcnow()
        await session.commit()
    return {"ok": True, "id": outbox_id, "status": "pending"}


