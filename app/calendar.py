from datetime import date, datetime
from zoneinfo import ZoneInfo
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.status import HTTP_303_SEE_OTHER

router = APIRouter()
SOURCE = "https://partner.steamgames.com/doc/marketing/upcoming_events?l=brazilian"
EVENTS = [
    ("Promoção de Inverno Steam 2026", date(2026, 12, 17), date(2027, 1, 4),
     "https://partner.steamgames.com/doc/marketing/upcoming_events/2026_winter_sale"),
    ("Promoção de Primavera Steam 2027", date(2027, 3, 18), date(2027, 3, 25), SOURCE),
    ("Promoção de Verão Steam 2027", date(2027, 6, 24), date(2027, 7, 8), SOURCE),
]


def authorized(request: Request) -> bool:
    return request.session.get("authenticated") is True


@router.get("/calendar", response_class=HTMLResponse)
async def calendar_page(request: Request):
    if not authorized(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    return HTMLResponse("""<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Calendário Steam · Steam Deals</title>
<style>
body{margin:0;background:#101820;color:#e8f0f5;font:15px system-ui;padding:28px}
main{max-width:1100px;margin:auto}a{color:#66c0f4}.muted{color:#91a6b3}
nav{display:flex;gap:16px;margin-bottom:30px;flex-wrap:wrap}
nav a{padding:9px 13px;border:1px solid #2c4351;border-radius:9px;text-decoration:none}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin-top:22px}
.card{background:#182630;border:1px solid #2c4351;border-radius:13px;padding:20px}
strong{color:#9bdc5b;font-size:20px}
</style><main><nav><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/logout">Sair</a></nav>
<h1>Calendário Steam</h1><p class="muted">Promoções sazonais com datas anunciadas oficialmente.</p>
<div class="grid" id="events">Carregando…</div>
<p class="muted">Eventos sem data oficial confirmada não recebem contagem regressiva.
<a href="https://partner.steamgames.com/doc/marketing/upcoming_events?l=brazilian" target="_blank" rel="noopener">Consultar calendário oficial Steamworks ↗</a></p>
<script>
fetch('/api/sales').then(r=>r.json()).then(d=>{
document.querySelector('#events').innerHTML=d.events.map(e=>'<article class="card"><div class="muted">Promoção sazonal</div><h2>'+e.name+'</h2><p>'+e.start_label+' – '+e.end_label+'</p><strong>'+(e.status==='upcoming'?e.days_until+' dias até começar':e.status==='active'?'Em andamento':'Encerrada')+'</strong><p><a href="'+e.source_url+'" target="_blank" rel="noopener">Fonte oficial ↗</a></p></article>').join('');
}).catch(()=>document.querySelector('#events').textContent='Não foi possível carregar o calendário.');
</script></main></html>""")


@router.get("/api/sales")
async def api_sales(request: Request):
    if not authorized(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    today = datetime.now(ZoneInfo('America/Sao_Paulo')).date()
    events = []
    for name, start, end, url in EVENTS:
        status = "upcoming" if today < start else "active" if today <= end else "ended"
        events.append({
            "name": name,
            "start_label": start.strftime("%d/%m/%Y"),
            "end_label": end.strftime("%d/%m/%Y"),
            "status": status,
            "days_until": max((start - today).days, 0),
            "source_url": url,
        })
    return {"events": events}
