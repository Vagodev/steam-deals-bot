from datetime import timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select, desc, update
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import Game, WatchPriceEvent, DashboardWatch

router = APIRouter()


def authenticated(request):
    return request.session.get("authenticated") is True


@router.get("/notifications", response_class=HTMLResponse)
async def notifications_page(request: Request):
    if not authenticated(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Notificações · Steam Deals</title><style>
:root{--bg:#101820;--panel:#182630;--line:#2c4351;--text:#e8f0f5;--muted:#91a6b3;--blue:#66c0f4;--green:#9bdc5b;--red:#ff7272;--gold:#ffd479}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 50% -20%,#24465b 0,transparent 48%),var(--bg);color:var(--text);font:14px system-ui}.layout{max-width:1100px;margin:auto;padding:26px 24px 60px}
a{color:var(--blue);text-decoration:none}.nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:28px}.nav a,.btn{padding:9px 13px;border:1px solid var(--line);border-radius:9px;color:var(--text);background:#182630}
h1{font-size:27px;margin:0 0 5px}.muted{color:var(--muted)}.toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:20px 0}.panel{background:linear-gradient(145deg,#1b2b36,#17242e);border:1px solid var(--line);border-radius:13px;padding:16px;margin:10px 0}
.event{display:flex;align-items:flex-start;gap:14px}.event.unread{border-color:#47718a;background:linear-gradient(145deg,#203746,#172630)}.symbol{font-size:24px;min-width:30px}.event-main{flex:1;min-width:0}.event-title{font-weight:750;font-size:15px}.event-meta{color:var(--muted);font-size:12px;margin-top:5px}.change{font-weight:800;margin-top:7px}.down{color:var(--green)}.up{color:var(--red)}.low{color:var(--gold)}button{cursor:pointer}.empty{text-align:center;padding:35px;color:var(--muted)}
@media(max-width:600px){.layout{padding:18px 13px}.toolbar{align-items:flex-start;flex-direction:column}}
</style><main class="layout"><nav class="nav"><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/favorites">★ Favoritos</a><a href="/alerts">◉ Alertas</a><a href="/insights">◈ Inteligência</a><a href="/watchlist">◎ Monitoramento</a><a href="/notifications">♧ Notificações</a><a href="/logout">Sair</a></nav>
<h1>♧ Notificações inteligentes</h1><p class="muted">Mudanças de preço detectadas nos jogos da sua lista de monitoramento.</p>
<div class="toolbar"><span class="muted" id="summary">Carregando notificações…</span><button class="btn" id="read-all">Marcar todas como lidas</button></div>
<div id="events"><div class="panel empty">Carregando…</div></div>
</main><script>
const money=c=>'R$ '+(Number(c||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const meta={new_low:{icon:'🏆',title:'Novo menor preço observado',cls:'low'},price_drop:{icon:'📉',title:'O preço caiu',cls:'down'},price_rise:{icon:'📈',title:'O preço subiu',cls:'up'}};
async function load(){const r=await fetch('/api/watch-notifications');if(!r.ok)throw Error();const d=await r.json();document.querySelector('#summary').textContent=d.unread+' não lidas · '+d.total+' notificações recentes';document.querySelector('#events').innerHTML=d.items.length?d.items.map(x=>{const m=meta[x.event_type]||meta.price_drop;const diff=x.current_cents-x.previous_cents;return '<article class="panel event '+(!x.is_read?'unread':'')+'"><div class="symbol">'+m.icon+'</div><div class="event-main"><div class="event-title"><a href="/game/'+x.app_id+'">'+esc(x.name)+'</a> · '+m.title+'</div><div class="change '+m.cls+'">'+money(x.previous_cents)+' → '+money(x.current_cents)+' ('+(diff<0?'−':' +')+money(Math.abs(diff))+')</div><div class="event-meta">'+esc(x.created_at)+' · AppID '+x.app_id+(x.is_read?'':' · Não lida')+'</div></div>'+(x.is_read?'':'<button class="btn mark" data-id="'+x.id+'">Marcar lida</button>')+'</article>'}).join(''):'<div class="panel empty">Nenhuma mudança de preço detectada. Adicione jogos em Monitoramento para começar.</div>'}
document.querySelector('#events').addEventListener('click',async e=>{const b=e.target.closest('[data-id]');if(!b)return;const r=await fetch('/api/watch-notifications/'+b.dataset.id+'/read',{method:'POST'});if(r.ok)load()});
document.querySelector('#read-all').addEventListener('click',async()=>{const r=await fetch('/api/watch-notifications/read-all',{method:'POST'});if(r.ok)load()});
load().catch(()=>document.querySelector('#events').innerHTML='<div class="panel empty">Não foi possível carregar as notificações.</div>');
</script></html>"""
    return HTMLResponse(page)


@router.get("/api/watch-notifications")
async def list_watch_notifications(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        total_rows = (await session.execute(
            select(WatchPriceEvent, Game).join(Game, Game.app_id == WatchPriceEvent.app_id).join(DashboardWatch, DashboardWatch.app_id == WatchPriceEvent.app_id)
            .order_by(desc(WatchPriceEvent.created_at), desc(WatchPriceEvent.id)).limit(100)
        )).all()
        unread = sum(1 for event, game in total_rows if not event.is_read)
        items = []
        for event, game in total_rows:
            created = event.created_at
            if created and created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            items.append({
                "id": event.id, "app_id": int(game.app_id), "name": game.name,
                "event_type": event.event_type, "previous_cents": event.previous_cents,
                "current_cents": event.current_cents, "is_read": event.is_read,
                "created_at": created.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC") if created else "",
            })
    return {"total": len(items), "unread": unread, "items": items}


@router.post("/api/watch-notifications/{event_id}/read")
async def mark_watch_notification_read(request: Request, event_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        event = await session.get(WatchPriceEvent, event_id)
        if event is not None:
            event.is_read = True
            await session.commit()
    return {"ok": True}


@router.post("/api/watch-notifications/read-all")
async def mark_all_watch_notifications_read(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        await session.execute(
            update(WatchPriceEvent).where(WatchPriceEvent.is_read.is_(False))
            .values(is_read=True)
        )
        await session.commit()
    return {"ok": True}
