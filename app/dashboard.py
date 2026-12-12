import hmac
import hashlib
import json
import time
from collections import defaultdict
from datetime import date, datetime
from html import escape
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy import select, func, desc, delete, text
from starlette.status import HTTP_303_SEE_OTHER

from app.config import settings
from app.db import SessionLocal
from app.models import Game, CurrentPromotion, CurrentFreePromotion, DashboardLoginAttempt
from app.calendar import EVENTS

router = APIRouter()
LOGIN_ATTEMPT_LIMIT = 5
LOGIN_WINDOW_SECONDS = 15 * 60

# Classificação local derivada dos marcadores populares (sem novas chamadas externas).
GAME_TYPE_TAGS = {
    "action": ("Action", "Hack and Slash", "Beat 'em up", "Action Roguelike", "Action-Adventure"),
    "fps": ("FPS", "Shooter", "First-Person Shooter", "Third-Person Shooter", "Tactical Shooter", "Hero Shooter", "Looter Shooter", "Boomer Shooter"),
    "rpg": ("RPG", "Action RPG", "JRPG", "CRPG", "MMORPG", "Party-Based RPG", "Dungeon Crawler", "Souls-like"),
    "adventure": ("Adventure", "Story Rich", "Exploration", "Walking Simulator", "Visual Novel", "Choose Your Own Adventure"),
    "strategy": ("Strategy", "Turn-Based Strategy", "Real-Time Strategy", "RTS", "Grand Strategy", "4X", "Tower Defense", "Auto Battler"),
    "simulation": ("Simulation", "Management", "Life Sim", "Farming Sim", "City Builder", "Building", "Space Sim", "Dating Sim"),
    "survival": ("Survival", "Open World Survival Craft", "Crafting", "Base Building", "Zombies"),
    "horror": ("Horror", "Psychological Horror", "Survival Horror"),
    "racing_sports": ("Racing", "Sports", "Driving", "Automobile Sim", "Cycling"),
    "platform_puzzle": ("Platformer", "Precision Platformer", "Puzzle", "Puzzle Platformer", "Metroidvania", "Sokoban"),
    "casual": ("Casual", "Relaxing", "Cozy", "Family Friendly", "Party Game"),
    "fighting": ("Fighting", "2D Fighter", "3D Fighter", "Martial Arts", "Wrestling"),
}
GAME_TYPE_GENRES = {
    "action": ("Action",), "rpg": ("RPG",), "adventure": ("Adventure",),
    "strategy": ("Strategy",), "simulation": ("Simulation",),
    "racing_sports": ("Racing", "Sports"), "casual": ("Casual",),
}
GAME_TYPE_LABELS = {
    "action": "Ação", "fps": "FPS e Tiro", "rpg": "RPG", "adventure": "Aventura",
    "strategy": "Estratégia", "simulation": "Simulação", "survival": "Sobrevivência",
    "horror": "Terror", "racing_sports": "Corrida e Esportes",
    "platform_puzzle": "Plataforma e Puzzle", "casual": "Casual e Relaxante",
    "fighting": "Luta", "other": "Outros / Não classificados",
}


def _normalize_tag(value: str) -> str:
    return " ".join(str(value or "").casefold().replace("-", " ").replace("_", " ").split())


def classify_game_types(popular_tags, genres=None) -> list[str]:
    """Prioriza tags comunitárias; usa gêneros oficiais quando elas não classificam."""
    tags = {_normalize_tag(tag) for tag in (popular_tags or [])}
    matched = [key for key, aliases in GAME_TYPE_TAGS.items()
               if any(_normalize_tag(alias) in tags for alias in aliases)]
    if matched:
        return matched
    official_genres = {_normalize_tag(genre) for genre in (genres or [])}
    genre_matches = [key for key, aliases in GAME_TYPE_GENRES.items()
                     if any(_normalize_tag(alias) in official_genres for alias in aliases)]
    return genre_matches or ["other"]


def _tag_search_patterns(alias: str) -> set[str]:
    """Include common Steam spelling variants used by the normalized classifier."""
    value = str(alias).casefold()
    return {
        value,
        value.replace("-", " "),
        value.replace("_", " "),
        value.replace(" ", "-"),
        value.replace(" ", "_"),
    }


def _game_type_predicate(game_type: str):
    aliases = GAME_TYPE_TAGS.get(game_type)
    from sqlalchemy import and_, not_, or_

    all_aliases = {alias for values in GAME_TYPE_TAGS.values() for alias in values}
    all_genres = {alias for values in GAME_TYPE_GENRES.values() for alias in values}

    def matches(column, aliases_to_match):
        patterns = {pattern for alias in aliases_to_match for pattern in _tag_search_patterns(alias)}
        return or_(*(func.lower(column).like('%"' + pattern + '"%') for pattern in patterns)) if patterns else None

    any_tag_match = matches(Game.popular_tags, all_aliases)
    if game_type == "other":
        any_genre_match = matches(Game.genres, all_genres)
        return not_(or_(any_tag_match, any_genre_match))

    selected_tag_match = matches(Game.popular_tags, set(aliases or ()))
    selected_genre_match = matches(Game.genres, set(GAME_TYPE_GENRES.get(game_type, ())))
    if selected_tag_match is None:
        return selected_genre_match
    if selected_genre_match is None:
        return selected_tag_match
    # Genres are a fallback only when no recognized community tag exists.
    return or_(selected_tag_match, and_(not_(any_tag_match), selected_genre_match))



_login_attempts: dict[str, list[float]] = defaultdict(list)


def auth(request: Request) -> bool:
    return request.session.get("authenticated") is True


def login_retry_after(client_key: str, now: float | None = None) -> int:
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
    if len(_login_attempts) > 1024:
        oldest = sorted(_login_attempts, key=lambda key: _login_attempts[key][-1] if _login_attempts[key] else current)
        for key in oldest[:len(_login_attempts) - 1024]:
            _login_attempts.pop(key, None)


def clear_login_failures(client_key: str) -> None:
    _login_attempts.pop(client_key, None)


async def persistent_login_retry_after(client_key: str, *, record_failure: bool = False, clear: bool = False) -> int:
    """Read/update a shared login throttle; PostgreSQL advisory locks serialize each client key."""
    now = time.time()
    client_hash = hashlib.sha256(client_key.encode("utf-8")).hexdigest()
    async with SessionLocal() as session:
        if session.bind.dialect.name == "postgresql":
            lock_key = int.from_bytes(
                hashlib.sha256(("dashboard-login:" + client_hash).encode("ascii")).digest()[:8],
                byteorder="big", signed=True,
            )
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_key)"),
                {"lock_key": lock_key},
            )

        await session.execute(delete(DashboardLoginAttempt).where(
            DashboardLoginAttempt.attempted_at < now - (2 * LOGIN_WINDOW_SECONDS)
        ))
        if clear:
            await session.execute(delete(DashboardLoginAttempt).where(
                DashboardLoginAttempt.client_key_hash == client_hash
            ))
            await session.commit()
            return 0

        attempts = (await session.execute(
            select(DashboardLoginAttempt.attempted_at)
            .where(
                DashboardLoginAttempt.client_key_hash == client_hash,
                DashboardLoginAttempt.attempted_at >= now - LOGIN_WINDOW_SECONDS,
            )
            .order_by(DashboardLoginAttempt.attempted_at.asc())
        )).scalars().all()

        if len(attempts) >= LOGIN_ATTEMPT_LIMIT:
            retry_after = max(1, int(LOGIN_WINDOW_SECONDS - (now - attempts[0])))
        else:
            retry_after = 0
            if record_failure:
                session.add(DashboardLoginAttempt(
                    client_key_hash=client_hash,
                    attempted_at=now,
                ))
        await session.commit()
        return retry_after


def shell(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#101820"><title>{escape(title)} · Steam Deals</title>
<style>
:root{{--bg:#101820;--panel:#182630;--panel2:#203543;--line:#2c4351;--text:#e8f0f5;--muted:#91a6b3;--blue:#66c0f4;--green:#9bdc5b;--gold:#f5c451}}
*{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(ellipse at 50% -20%,#24465b 0,transparent 48%),var(--bg);color:var(--text);font:14px Inter,system-ui,Segoe UI,Arial}}
a{{color:var(--blue);text-decoration:none}}a:hover{{text-decoration:underline}}main{{max-width:1380px;margin:auto;padding:28px 24px 60px}}
header{{display:flex;justify-content:space-between;align-items:center;margin-bottom:28px;gap:16px}}.brand{{font-size:21px;font-weight:850}}.brand b{{color:var(--blue)}}.muted{{color:var(--muted)}}h1{{font-size:28px;margin:0 0 6px;letter-spacing:-.6px}}h2{{font-size:19px;margin:0 0 10px}}
.panel{{background:linear-gradient(145deg,#1b2b36,#17242e);border:1px solid var(--line);border-radius:14px;padding:19px}}
.hero{{display:grid;grid-template-columns:1.35fr 1fr;gap:16px;margin:22px 0}}.sale{{background:linear-gradient(125deg,#23485d,#182630 75%);min-height:190px;display:flex;flex-direction:column;justify-content:center}}
.sale-tag{{color:var(--gold);font-size:11px;font-weight:800;letter-spacing:1.2px;text-transform:uppercase}}.sale h2{{font-size:25px;margin:10px 0}}.countdown{{font-size:29px;font-weight:850;color:var(--green);margin-top:5px}}
.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}.stat{{background:#111f29;border:1px solid var(--line);border-radius:11px;padding:15px}}.stat small{{color:var(--muted)}}.stat strong{{display:block;font-size:25px;margin-top:7px}}
.toolbar{{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:20px 0 12px}}input,select{{background:#101c25;border:1px solid var(--line);border-radius:8px;color:var(--text);padding:11px}}input[type=search]{{min-width:240px;flex:1}}.filters{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:12px 0 18px}}.filter-box{{background:#14232d;border:1px solid var(--line);border-radius:10px;padding:13px}}.filter-box label{{display:block;color:var(--muted);font-size:12px;margin-bottom:8px}}.filter-box input[type=range]{{width:100%;padding:0;accent-color:var(--blue)}}.filter-values{{display:flex;justify-content:space-between;font-weight:750;color:var(--blue)}}.category-tag{{display:inline-block;margin-top:5px;padding:3px 7px;border-radius:6px;background:#263f50;color:#b8e3ff;font-size:11px}}
.table-wrap{{overflow:auto;border:1px solid var(--line);border-radius:12px;background:#172630}}table{{width:100%;border-collapse:collapse;min-width:700px}}th,td{{padding:12px 14px;text-align:left;border-bottom:1px solid #2a3d49}}th{{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.7px;background:#1b2d38}}tr:last-child td{{border-bottom:0}}
.game{{display:flex;align-items:center;gap:12px;min-width:250px}}.game img{{width:104px;height:49px;object-fit:cover;border-radius:5px;background:#253946}}.game-name{{font-weight:700;color:var(--text)}}.discount{{color:var(--green);font-weight:850}}.price{{font-size:16px;font-weight:800}}.old{{color:var(--muted);text-decoration:line-through;font-size:12px}}.empty{{padding:30px;text-align:center;color:var(--muted)}}
.status{{padding:7px 10px;border:1px solid var(--line);border-radius:9px;color:var(--green)}}.foot{{color:var(--muted);font-size:12px;margin-top:18px}}.pagination{{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 2px;color:var(--muted)}}.pagination-controls{{display:flex;align-items:center;gap:8px}}.pagination .btn:disabled{{opacity:.4;cursor:not-allowed}}.page-info{{font-size:12px;text-align:center}}
.login{{max-width:420px;margin:12vh auto}}.login input{{width:100%}}button{{cursor:pointer}}.btn{{padding:10px 14px;border:1px solid var(--line);border-radius:9px;color:var(--text);background:#182630}}
@media(max-width:760px){{main{{padding:16px 12px 34px}}header{{align-items:flex-start;flex-direction:column;gap:10px;margin-bottom:20px}}header>div:last-child{{width:100%}}.status{{display:inline-block}}.hero{{grid-template-columns:1fr;gap:12px;margin:16px 0}}.sale{{min-height:155px}}.sale h2{{font-size:21px}}.countdown{{font-size:25px}}.stats{{grid-template-columns:1fr}}.stat{{padding:12px}}.stat strong{{font-size:18px;overflow-wrap:anywhere}}h1{{font-size:23px}}h2{{font-size:18px}}.toolbar{{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:16px 0 10px}}.toolbar input[type=search],.toolbar select{{width:100%;min-width:0;grid-column:1/-1}}.toolbar #sort{{grid-column:1}}.toolbar .btn{{grid-column:2;width:100%;padding:10px 8px}}.filters{{grid-template-columns:1fr;gap:9px;margin:10px 0 14px}}.filter-box{{padding:11px}}.table-wrap{{overflow:visible;border:0;background:transparent}}table{{display:block;min-width:0;width:100%}}thead{{display:none}}tbody{{display:grid;gap:10px}}tbody tr{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));background:#172630;border:1px solid var(--line);border-radius:11px;overflow:hidden}}tbody td{{display:block;min-width:0;padding:9px 10px;border-bottom:1px solid #2a3d49;overflow-wrap:anywhere}}tbody td:first-child{{grid-column:1/-1}}tbody td:last-child{{border-bottom:0}}tbody td::before{{content:attr(data-label);display:block;color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px}}tbody td:first-child::before{{display:none}}.game{{min-width:0;gap:9px;align-items:flex-start}}.game img{{width:88px;height:52px;flex:0 0 88px}}.game-name{{overflow-wrap:anywhere}}.category-tag{{white-space:normal;line-height:1.5}}.foot{{line-height:1.5}}}}
@media(max-width:380px){{main{{padding-left:9px;padding-right:9px}}.toolbar{{grid-template-columns:1fr}}.toolbar #sort,.toolbar .btn{{grid-column:1}}.game img{{width:72px;height:43px;flex-basis:72px}}}}
</style></head><body><main>{body}</main></body></html>"""


def login_html(message: str = "") -> str:
    body = f'<section class="panel login"><div class="brand">🎮 STEAM <b>DEALS</b></div><h1 style="margin-top:24px">Entrar no painel</h1><p class="muted">Acesso administrativo.</p>{message}<form method="post" action="/login"><p><input name="username" placeholder="Usuário" required></p><p><input name="password" type="password" placeholder="Senha" required></p><button class="btn" style="width:100%">Entrar</button></form></section>'
    return shell("Login", body)


def sale_payload():
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    events = []
    for name, start, end, url in EVENTS:
        status = "upcoming" if today < start else "active" if today <= end else "ended"
        events.append({"name": name, "start": start.isoformat(), "end": end.isoformat(),
                       "start_label": start.strftime("%d/%m/%Y"), "end_label": end.strftime("%d/%m/%Y"),
                       "status": status, "days_until": max((start - today).days, 0), "source_url": url})
    events.sort(key=lambda event: event["start"])
    featured = next((event for event in events if event["status"] == "active"), None)
    if featured is None:
        featured = next((event for event in events if event["status"] == "upcoming"), None)
    return {"featured": featured, "events": events}


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if auth(request):
        return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    return HTMLResponse(login_html())


@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    key = request.client.host if request.client else "unknown"
    retry = await persistent_login_retry_after(key)
    if retry:
        return HTMLResponse(login_html('<p style="color:#ff7272">Muitas tentativas. Aguarde e tente novamente.</p>'),
                            status_code=429, headers={"Retry-After": str(retry)})
    valid_user = hmac.compare_digest(username.encode(), settings.dashboard_username.encode())
    valid_password = bool(settings.dashboard_password) and hmac.compare_digest(password.encode(), settings.dashboard_password.encode())
    if valid_user and valid_password:
        await persistent_login_retry_after(key, clear=True)
        request.session.clear()
        request.session["authenticated"] = True
        return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    await persistent_login_retry_after(key, record_failure=True)
    return HTMLResponse(login_html('<p style="color:#ff7272">Credenciais inválidas.</p>'), status_code=401)


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    # Painel público somente para leitura: não exige sessão.
    body = """
<header><div><div class="brand">🎮 STEAM <b>DEALS</b></div><div class="muted">Painel público de observação · Steam Brasil</div></div><div style="display:flex;gap:12px;align-items:center"><span class="status">● Monitoramento automático</span></div></header>
<section><h1>Promoções Steam</h1><div class="muted">Acompanhe as grandes promoções sazonais e todos os descontos encontrados pelo monitoramento.</div></section>
<div class="hero"><article class="panel sale" id="featured-sale"><div class="sale-tag">Próxima grande promoção Steam</div><h2>Carregando calendário…</h2></article><div class="panel"><h2>Última coleta</h2><div class="stats" id="stats"><div class="stat"><small>Horário da última coleta</small><strong>—</strong></div></div><p class="muted" style="margin:14px 0 0">O coletor atualiza automaticamente, sem precisar cadastrar jogos.</p></div></div>
<div style="display:flex;justify-content:space-between;gap:12px;align-items:end;flex-wrap:wrap"><div><h2 style="margin-bottom:4px">Todos os jogos em promoção</h2><div class="muted" id="count">Carregando ofertas…</div></div><span class="muted">Atualização automática a cada 60 segundos</span></div>
<div class="toolbar"><input id="q" type="search" placeholder="Buscar jogo pelo nome"><select id="game-type"><option value="">Todos os tipos de jogo</option></select><select id="sort"><option value="discount">Maior desconto</option><option value="price">Menor preço</option><option value="recent">Mais recentes</option></select></div><div class="filters"><div class="filter-box"><label>Preço mínimo</label><input id="min-price" type="range" min="100" max="50000" step="100" value="100"><div class="filter-values"><span>Mínimo</span><strong id="min-price-label">R$ 1,00</strong></div></div><div class="filter-box"><label>Preço máximo</label><input id="max-price" type="range" min="100" max="50000" step="100" value="50000"><div class="filter-values"><span>Máximo</span><strong id="max-price-label">R$ 500,00</strong></div></div></div>
<div class="table-wrap"><table><thead><tr><th>Jogo</th><th>Desconto</th><th>Preço atual</th><th>Preço original</th><th>Coletado em</th></tr></thead><tbody id="offers"><tr><td colspan="5" class="empty">Carregando…</td></tr></tbody></table></div><div class="pagination" id="offers-pagination"><span class="page-info" id="offers-page-info">Página 1</span><div class="pagination-controls"><button class="btn" id="offers-prev" disabled>Anterior</button><button class="btn" id="offers-next" disabled>Próxima</button></div></div>
<section style="margin-top:30px"><div style="display:flex;justify-content:space-between;gap:12px;align-items:end;flex-wrap:wrap"><div><h2 style="margin-bottom:4px">Jogos grátis por tempo limitado</h2><div class="muted" id="free-count">Carregando ofertas gratuitas…</div></div><span class="muted">Free to Keep e Fim de Semana Grátis</span></div>
<div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Jogo</th><th>Tipo de oferta</th><th>Preço normal</th><th>Termina em</th><th>Coletado em</th></tr></thead><tbody id="free-offers"><tr><td colspan="5" class="empty">Carregando…</td></tr></tbody></table></div><div class="pagination" id="free-pagination"><span class="page-info" id="free-page-info">Página 1</span><div class="pagination-controls"><button class="btn" id="free-prev" disabled>Anterior</button><button class="btn" id="free-next" disabled>Próxima</button></div></div></section>
<div class="foot">Preços e descontos são coletados automaticamente da Steam Brasil. A cobertura depende dos dados públicos disponibilizados pela loja e não representa necessariamente 100% do catálogo.</div>
<script>
const PAGE_SIZE=20;let offersPage=1,freePage=1;\nconst fmt=v=>'R$ '+(Number(v||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function renderRows(items){return items.map(x=>'<tr><td data-label="Jogo"><div class="game"><img loading="lazy" src="'+esc(x.image||'')+'" alt=""><div><a class="game-name" href="'+esc(x.url)+'" target="_blank" rel="noopener">'+esc(x.name)+'</a><div class="muted">AppID '+x.app_id+'</div><span class="category-tag">'+esc((x.categories||[]).slice(0,3).join(' · ')||'Categoria não informada')+'</span><br><span class="category-tag">'+esc((x.game_types||[]).map(t=>t.label).join(' · ')||'Outros / Não classificados')+'</span></div></div></td><td data-label="Desconto" class="discount">'+(x.discount||0)+'%'+(x.is_free?' · GRÁTIS':'')+'</td><td data-label="Preço atual" class="price">'+fmt(x.final_cents)+'</td><td data-label="Preço original"><span class="old">'+fmt(x.original_cents)+'</span></td><td data-label="Coletado em" class="muted">'+esc(x.observed_at)+'</td></tr>').join('')}
function renderFreeRows(items){return items.map(x=>'<tr><td data-label="Jogo"><div class="game"><img loading="lazy" src="'+esc(x.image||'')+'" alt=""><div><a class="game-name" href="'+esc(x.url)+'" target="_blank" rel="noopener">'+esc(x.name)+'</a><div class="muted">AppID '+x.app_id+'</div><span class="category-tag">'+esc((x.categories||[]).slice(0,3).join(' · ')||'Categoria não informada')+'</span><br><span class="category-tag">'+esc((x.game_types||[]).map(t=>t.label).join(' · ')||'Outros / Não classificados')+'</span></div></div></td><td data-label="Tipo de oferta" class="discount">'+esc(x.kind_label)+'</td><td data-label="Preço normal" class="price">'+fmt(x.original_cents)+'</td><td data-label="Termina em" class="muted">'+esc(x.ends_at||'Não informado pela Steam')+'</td><td data-label="Coletado em" class="muted">'+esc(x.observed_at)+'</td></tr>').join('')}
async function loadFreePromotions(){const p=new URLSearchParams({q:document.querySelector('#q').value,game_type:document.querySelector('#game-type').value,page:String(freePage),page_size:String(PAGE_SIZE)});const r=await fetch('/api/free-promotions?'+p);if(!r.ok)throw Error();const d=await r.json();const pages=Math.max(1,Math.ceil(d.total/PAGE_SIZE));if(freePage>pages){freePage=pages;return loadFreePromotions()}document.querySelector('#free-count').textContent=d.total.toLocaleString('pt-BR')+' ofertas gratuitas encontradas';document.querySelector('#free-offers').innerHTML=d.items.length?renderFreeRows(d.items):'<tr><td colspan="5" class="empty">Nenhuma oferta gratuita temporária identificada no momento.</td></tr>';document.querySelector('#free-page-info').textContent='Página '+freePage+' de '+pages+' · '+d.items.length+' itens nesta página';document.querySelector('#free-prev').disabled=freePage<=1;document.querySelector('#free-next').disabled=freePage>=pages;document.querySelector('#free-pagination').hidden=d.total===0}
async function loadSales(){const r=await fetch('/api/sales');const d=await r.json();const e=d.featured;const el=document.querySelector('#featured-sale');if(!e){el.innerHTML='<div class="sale-tag">Calendário Steam</div><h2>Nenhuma grande promoção futura confirmada</h2><div class="muted">Novas datas aparecerão aqui quando forem anunciadas oficialmente.</div>';return}const active=e.status==='active';el.innerHTML='<div class="sale-tag">'+(active?'Grande promoção em andamento':'Próxima grande promoção Steam')+'</div><h2>'+esc(e.name)+'</h2><div class="muted">'+e.start_label+' até '+e.end_label+'</div><div class="countdown">'+(active?'Acontecendo agora':e.days_until+' dias')+'</div><div class="muted">'+(active?'Aproveite os descontos enquanto a promoção está ativa.':'para começar')+' · <a href="'+esc(e.source_url)+'" target="_blank" rel="noopener">Fonte oficial Steamworks</a></div>'}
async function loadOffers(){const p=new URLSearchParams({page:String(offersPage),page_size:String(PAGE_SIZE),q:document.querySelector('#q').value,sort:document.querySelector('#sort').value,min_price_cents:document.querySelector('#min-price').value,max_price_cents:document.querySelector('#max-price').value,game_type:document.querySelector('#game-type').value});const r=await fetch('/api/offers?'+p);if(!r.ok)throw Error();const d=await r.json();const pages=Math.max(1,Math.ceil(d.total/PAGE_SIZE));if(offersPage>pages){offersPage=pages;return loadOffers()}const typeSelect=document.querySelector('#game-type');const selectedType=typeSelect.value;typeSelect.innerHTML='<option value="">Todos os tipos de jogo</option>'+(d.game_types||[]).map(x=>'<option value="'+esc(x.value)+'">'+esc(x.label)+'</option>').join('');typeSelect.value=selectedType;document.querySelector('#count').textContent=d.total.toLocaleString('pt-BR')+' jogos em promoção encontrados';document.querySelector('#offers').innerHTML=d.items.length?renderRows(d.items):'<tr><td colspan="5" class="empty">Nenhuma oferta encontrada com esses filtros.</td></tr>';document.querySelector('#offers-page-info').textContent='Página '+offersPage+' de '+pages+' · '+d.items.length+' itens nesta página';document.querySelector('#offers-prev').disabled=offersPage<=1;document.querySelector('#offers-next').disabled=offersPage>=pages;document.querySelector('#offers-pagination').hidden=d.total===0;document.querySelector('#stats').innerHTML='<div class="stat"><small>Horário da última coleta</small><strong style="font-size:15px">'+esc(d.last_scan||'—')+'</strong></div>'}
async function refresh(){try{await Promise.all([loadSales(),loadOffers(),loadFreePromotions()])}catch(_){document.querySelector('#offers').innerHTML='<tr><td colspan="5" class="empty">Não foi possível carregar as ofertas. Tente novamente.</td></tr>'}}
document.querySelector('#q').addEventListener('input',()=>{offersPage=1;freePage=1;loadOffers().catch(()=>{});loadFreePromotions().catch(()=>{})});document.querySelector('#sort').addEventListener('change',()=>{offersPage=1;loadOffers().catch(()=>{})});document.querySelector('#game-type').addEventListener('change',()=>{offersPage=1;freePage=1;loadOffers().catch(()=>{});loadFreePromotions().catch(()=>{})});document.querySelector('#offers-prev').addEventListener('click',()=>{if(offersPage>1){offersPage--;loadOffers().catch(()=>{})}});document.querySelector('#offers-next').addEventListener('click',()=>{offersPage++;loadOffers().catch(()=>{})});document.querySelector('#free-prev').addEventListener('click',()=>{if(freePage>1){freePage--;loadFreePromotions().catch(()=>{})}});document.querySelector('#free-next').addEventListener('click',()=>{freePage++;loadFreePromotions().catch(()=>{})});function updatePriceLabels(){document.querySelector('#min-price-label').textContent=fmt(document.querySelector('#min-price').value);document.querySelector('#max-price-label').textContent=fmt(document.querySelector('#max-price').value)}for(const id of ['min-price','max-price'])document.querySelector('#'+id).addEventListener('input',()=>{const min=document.querySelector('#min-price'),max=document.querySelector('#max-price');if(Number(min.value)>Number(max.value)){if(id==='min-price')max.value=min.value;else min.value=max.value}updatePriceLabels();offersPage=1;loadOffers().catch(()=>{})});updatePriceLabels();refresh();setInterval(refresh,60000);
</script>"""
    return HTMLResponse(shell("Promoções", body))


@router.get("/api/sales")
async def api_sales(request: Request):
    return sale_payload()


@router.get("/api/offers")
async def api_offers(request: Request, q: str = "", sort: str = "discount", game_type: str = "",
                     min_price_cents: int = Query(default=100, ge=0, le=100000000),
                     max_price_cents: int = Query(default=50000, ge=0, le=100000000),
                     page: int = Query(default=1, ge=1),
                     page_size: int = Query(default=20, ge=1, le=100)):
    async with SessionLocal() as session:
        query = select(CurrentPromotion, Game).join(Game, Game.app_id == CurrentPromotion.app_id)
        if q.strip():
            term = f"%{q.strip()[:100]}%"
            query = query.where(Game.name.ilike(term))
        low, high = sorted((min_price_cents, max_price_cents))
        query = query.where(CurrentPromotion.final_cents >= low, CurrentPromotion.final_cents <= high)
        if game_type.strip() in GAME_TYPE_LABELS:
            query = query.where(_game_type_predicate(game_type.strip()))
        total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
        if sort == "price":
            order = CurrentPromotion.final_cents.asc()
        elif sort == "recent":
            order = CurrentPromotion.observed_at.desc()
        else:
            order = CurrentPromotion.discount_percent.desc()
        rows = (await session.execute(query.order_by(order, CurrentPromotion.observed_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
        latest_observed = await session.scalar(select(func.max(CurrentPromotion.observed_at)))
    items = []
    for promotion, game in rows:
        observed = promotion.observed_at
        try:
            game_categories = json.loads(game.categories or "[]")
        except (TypeError, ValueError):
            game_categories = []
        items.append({"app_id": int(game.app_id), "name": game.name, "image": game.header_image,
                      "categories": game_categories,
                      "game_types": [{"value": key, "label": GAME_TYPE_LABELS[key]} for key in classify_game_types(json.loads(game.popular_tags or "[]"), json.loads(game.genres or "[]"))],
                      "url": game.store_url, "discount": promotion.discount_percent,
                      "final_cents": promotion.final_cents, "original_cents": promotion.original_cents,
                      "is_free": promotion.is_free,
                      "observed_at": observed.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M") if observed else ""})
    last_scan = latest_observed.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M") if latest_observed else None
    return {"total": total, "page": page, "page_size": page_size, "last_scan": last_scan, "game_types": [{"value": key, "label": label} for key, label in GAME_TYPE_LABELS.items()], "items": items}

@router.get("/api/free-promotions")
async def api_free_promotions(request: Request, q: str = "", game_type: str = "",
                              page: int = Query(default=1, ge=1),
                              page_size: int = Query(default=20, ge=1, le=100)):
    async with SessionLocal() as session:
        query = select(CurrentFreePromotion, Game).join(Game, Game.app_id == CurrentFreePromotion.app_id)
        if q.strip():
            term = f"%{q.strip()[:100]}%"
            query = query.where(Game.name.ilike(term))
        if game_type.strip() in GAME_TYPE_LABELS:
            query = query.where(_game_type_predicate(game_type.strip()))
        total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = (await session.execute(
            query.order_by(CurrentFreePromotion.observed_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )).all()
    items = []
    for promotion, game in rows:
        observed = promotion.observed_at
        ends_at = promotion.ends_at
        items.append({
            "app_id": int(game.app_id), "name": game.name,
            "image": game.header_image, "url": game.store_url,
            "categories": json.loads(game.categories or "[]"),
            "game_types": [{"value": key, "label": GAME_TYPE_LABELS[key]} for key in classify_game_types(json.loads(game.popular_tags or "[]"), json.loads(game.genres or "[]"))],
            "kind": promotion.kind,
            "kind_label": "Grátis para sempre" if promotion.kind == "free_to_keep" else "Fim de semana grátis",
            "original_cents": promotion.original_cents, "ends_at": ends_at.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M") if ends_at else None,
            "observed_at": observed.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M") if observed else "",
        })
    return {"total": total, "page": page, "page_size": page_size, "items": items}
