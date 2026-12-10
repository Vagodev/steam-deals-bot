from datetime import datetime, timezone
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select, desc
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import DashboardWatch, Game, PriceObservation

router = APIRouter()


def authenticated(request):
    return request.session.get("authenticated") is True


@router.get("/watchlist", response_class=HTMLResponse)
async def watchlist_page(request: Request):
    if not authenticated(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monitoramento · Steam Deals</title><style>
:root{--bg:#101820;--panel:#182630;--line:#2c4351;--text:#e8f0f5;--muted:#91a6b3;--blue:#66c0f4;--green:#9bdc5b;--red:#ff7272}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 50% -20%,#24465b 0,transparent 48%),var(--bg);color:var(--text);font:14px system-ui}.layout{max-width:1300px;margin:auto;padding:26px 24px 60px}
a{color:var(--blue);text-decoration:none}.nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:28px}.nav a,.btn,input{padding:9px 13px;border:1px solid var(--line);border-radius:9px;color:var(--text);background:#182630}
h1{font-size:27px;margin:0 0 5px}.muted{color:var(--muted)}.panel{background:linear-gradient(145deg,#1b2b36,#17242e);border:1px solid var(--line);border-radius:13px;padding:17px;margin:18px 0}
.form{display:flex;gap:9px;flex-wrap:wrap}.form input{min-width:180px}.form button,button{cursor:pointer}.primary{background:#1b5878!important;border-color:#287ba4!important}
.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:12px;background:#172630}table{width:100%;border-collapse:collapse;min-width:850px}
th,td{padding:12px 14px;text-align:left;border-bottom:1px solid #2a3d49}th{color:var(--muted);font-size:11px;text-transform:uppercase}tr:last-child td{border:0}
.name{font-weight:700;color:var(--text)}.down{color:var(--green);font-weight:800}.up{color:var(--red);font-weight:800}.flat{color:var(--muted)}.stale{color:#ffd479}.empty{padding:30px;text-align:center;color:var(--muted)}
@media(max-width:600px){.layout{padding:18px 13px}}
</style><main class="layout"><nav class="nav"><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/favorites">★ Favoritos</a><a href="/alerts">◉ Alertas</a><a href="/insights">◈ Inteligência</a><a href="/watchlist">◎ Monitoramento</a><a href="/notifications">♧ Notificações</a><a href="/logout">Sair</a></nav>
<h1>◎ Monitoramento de jogos</h1><p class="muted">Acompanhe as variações de preço registradas pelo scanner, sem misturar esta lista com seus favoritos.</p>
<section class="panel"><form id="add" class="form"><input id="appid" type="number" min="1" placeholder="AppID do jogo na Steam" required><button class="btn primary" type="submit">Adicionar jogo</button></form><p id="message" class="muted">O jogo precisa estar catalogado em Ofertas ou Jogos.</p></section>
<div class="muted" id="count">Carregando lista…</div><div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Jogo</th><th>Preço atual observado</th><th>Anterior</th><th>Variação</th><th>Última observação</th><th>Ações</th></tr></thead><tbody id="items"><tr><td colspan="6" class="empty">Carregando…</td></tr></tbody></table></div>
<p class="muted" style="font-size:12px;margin-top:16px">A variação compara as duas observações mais recentes do bot. Uma observação antiga significa apenas que o scanner não voltou a registrar o jogo; não confirma o fim da promoção. O histórico começa quando o bot passou a monitorar os preços.</p></main>
<script>
const money=c=>'R$ '+(Number(c||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function row(g){let cls=g.trend==='queda'?'down':g.trend==='alta'?'up':'flat';let trend=g.change_cents===null?'—':(g.change_cents<0?'▼ ':g.change_cents>0?'▲ ':'＝ ')+money(Math.abs(g.change_cents))+' ('+(g.change_percent===null?'—':Math.abs(g.change_percent).toFixed(1).replace('.',',')+'%')+')';return '<tr><td><a class="name" href="/game/'+g.app_id+'">'+esc(g.name)+'</a><div class="muted">AppID '+g.app_id+'</div></td><td><strong>'+money(g.latest_cents)+'</strong></td><td>'+ (g.previous_cents===null?'—':money(g.previous_cents))+'</td><td class="'+cls+'">'+(g.trend==='queda'?'Queda · ':g.trend==='alta'?'Alta · ':g.trend==='estavel'?'Estável · ':'')+trend+'</td><td class="'+(g.is_stale?'stale':'muted')+'">'+esc(g.last_seen_label)+(g.is_stale?' · observação antiga':'')+'</td><td><a href="/game/'+g.app_id+'">Histórico</a> · <button class="btn remove" data-id="'+g.app_id+'">Remover</button></td></tr>'}
async function load(){const r=await fetch('/api/watchlist');if(!r.ok)throw Error();const d=await r.json();document.querySelector('#count').textContent=d.items.length+' jogos acompanhados';document.querySelector('#items').innerHTML=d.items.length?d.items.map(row).join(''):'<tr><td colspan="6" class="empty">Sua lista está vazia. Adicione um AppID acima.</td></tr>'}
document.querySelector('#add').addEventListener('submit',async e=>{e.preventDefault();const id=document.querySelector('#appid').value;const r=await fetch('/api/watchlist/'+id,{method:'POST'});const d=await r.json();document.querySelector('#message').textContent=r.ok?'Jogo adicionado ao monitoramento.':(d.error||'Não foi possível adicionar.');if(r.ok){document.querySelector('#appid').value='';load();}});
document.querySelector('#items').addEventListener('click',async e=>{const b=e.target.closest('[data-id]');if(!b)return;const r=await fetch('/api/watchlist/'+b.dataset.id,{method:'DELETE'});if(r.ok)load();});
load().catch(()=>document.querySelector('#items').innerHTML='<tr><td colspan="6" class="empty">Erro ao carregar o monitoramento.</td></tr>');
</script></html>"""
    return HTMLResponse(page)


@router.get("/api/watchlist")
async def list_watchlist(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        result = await session.execute(
            select(DashboardWatch, Game).join(Game, Game.app_id == DashboardWatch.app_id)
            .order_by(Game.name.asc())
        )
        rows = result.all()
        items = []
        now = datetime.now(timezone.utc)
        for watch, game in rows:
            history = (await session.execute(
                select(PriceObservation).where(PriceObservation.app_id == game.app_id)
                .order_by(desc(PriceObservation.observed_at), desc(PriceObservation.id)).limit(2)
            )).scalars().all()
            latest = history[0] if history else None
            previous = history[1] if len(history) > 1 else None
            change = latest.final_cents - previous.final_cents if latest and previous else None
            percent = (change / previous.final_cents * 100) if change is not None and previous.final_cents else None
            last_seen = latest.observed_at if latest else None
            if last_seen and last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=timezone.utc)
            age_hours = (now - last_seen).total_seconds() / 3600 if last_seen else None
            items.append({
                "app_id": int(game.app_id), "name": game.name,
                "latest_cents": latest.final_cents if latest else None,
                "previous_cents": previous.final_cents if previous else None,
                "change_cents": change, "change_percent": round(percent, 2) if percent is not None else None,
                "trend": "queda" if change is not None and change < 0 else "alta" if change is not None and change > 0 else "estavel" if change == 0 else "sem_dados",
                "last_seen": last_seen.isoformat() if last_seen else None,
                "last_seen_label": last_seen.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC") if last_seen else "Sem observações",
                "is_stale": age_hours is not None and age_hours >= 48,
            })
    return {"items": items}


@router.post("/api/watchlist/{app_id}")
async def add_watch(request: Request, app_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    if app_id <= 0:
        return JSONResponse({"error": "AppID inválido."}, status_code=400)
    async with SessionLocal() as session:
        game = await session.get(Game, app_id)
        if game is None:
            return JSONResponse({"error": "Jogo ainda não catalogado. Encontre-o primeiro em Ofertas ou Jogos."}, status_code=404)
        existing = await session.get(DashboardWatch, app_id)
        if existing is None:
            session.add(DashboardWatch(app_id=app_id))
            await session.commit()
    return {"ok": True, "app_id": app_id}


@router.delete("/api/watchlist/{app_id}")
async def remove_watch(request: Request, app_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        watch = await session.get(DashboardWatch, app_id)
        if watch is not None:
            await session.delete(watch)
            await session.commit()
    return {"ok": True, "app_id": app_id}
