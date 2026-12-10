from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select, desc
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import Game, Offer, PriceAlert

router = APIRouter()


def authenticated(request):
    return request.session.get("authenticated") is True


def money(cents):
    return f"R$ {int(cents or 0) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@router.get("/alerts", response_class=HTMLResponse)
async def alerts_page(request: Request, app_id: int | None = None):
    if not authenticated(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    preset = str(app_id or "")
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Alertas de preço · Steam Deals</title>
<style>
body{margin:0;padding:28px;background:#101820;color:#e8f0f5;font:15px system-ui}main{max-width:1100px;margin:auto}
a{color:#66c0f4;text-decoration:none}.nav{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:28px}
.nav a,.btn,input{padding:10px 13px;border:1px solid #2c4351;border-radius:9px;background:#182630;color:#e8f0f5}
.panel{background:#182630;border:1px solid #2c4351;border-radius:13px;padding:18px;margin:16px 0}
.muted{color:#91a6b3}.add{display:flex;gap:8px;flex-wrap:wrap}.add input{flex:1;min-width:150px}
.item{display:flex;align-items:center;gap:14px;padding:13px 0;border-bottom:1px solid #2c4351;flex-wrap:wrap}
.item .name{flex:1;min-width:180px;font-weight:700}.status{font-size:12px;padding:5px 8px;border-radius:7px;background:#233b2c;color:#9bdc5b}
.status.hit{background:#493b22;color:#ffd479}button{cursor:pointer}.remove{background:#39252a;border-color:#75404b}
@media(max-width:600px){body{padding:16px}}
</style><main><nav class="nav"><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/favorites">★ Favoritos</a><a href="/logout">Sair</a></nav>
<h1>◉ Alertas personalizados</h1><p class="muted">Defina o preço máximo que deseja pagar. O alerta será acionado quando o scanner encontrar o jogo nesse valor ou abaixo.</p>
<section class="panel"><form id="add" class="add"><input id="appid" type="number" min="1" placeholder="AppID do jogo" required value="__APPID__"><input id="target" type="number" min="0.01" step="0.01" placeholder="Preço-alvo (R$)" required><button class="btn" type="submit">Criar alerta</button></form><p id="message" class="muted">O jogo precisa estar catalogado pelo monitoramento. Verifique o AppID na página do jogo.</p></section>
<section class="panel"><h2>Seus alertas</h2><div id="items" class="muted">Carregando alertas…</div></section>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=c=>'R$ '+(Number(c||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
async function load(){const r=await fetch('/api/price-alerts');if(!r.ok)throw Error();const d=await r.json();document.querySelector('#items').innerHTML=d.items.length?d.items.map(a=>'<div class="item"><div class="name"><a href="/game/'+a.app_id+'">'+esc(a.name)+'</a><div class="muted">AppID '+a.app_id+' · Alvo: '+money(a.target_cents)+'</div></div><div>'+(a.triggered_at?'<span class="status hit">ATINGIDO · '+money(a.triggered_price_cents)+'</span>':a.enabled?'<span class="status">MONITORANDO</span>':'<span class="status">PAUSADO</span>')+'</div><button class="btn remove" data-id="'+a.id+'">Remover</button></div>').join(''):'Nenhum alerta criado ainda.';}
document.querySelector('#add').addEventListener('submit',async e=>{e.preventDefault();const msg=document.querySelector('#message');msg.textContent='Salvando…';const r=await fetch('/api/price-alerts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({app_id:Number(document.querySelector('#appid').value),target_price:document.querySelector('#target').value})});const d=await r.json();msg.textContent=r.ok?'Alerta criado. O monitoramento verificará nos próximos ciclos.':(d.error||'Não foi possível criar o alerta.');if(r.ok){document.querySelector('#target').value='';load();}});
document.querySelector('#items').addEventListener('click',async e=>{const b=e.target.closest('[data-id]');if(!b)return;const r=await fetch('/api/price-alerts/'+b.dataset.id,{method:'DELETE'});if(r.ok)load();});
load().catch(()=>document.querySelector('#items').textContent='Erro ao carregar alertas.');
</script></main></html>"""
    return HTMLResponse(page.replace("__APPID__", escape(preset)))


@router.get("/api/price-alerts")
async def list_price_alerts(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        result = await session.execute(
            select(PriceAlert, Game).join(Game, Game.app_id == PriceAlert.app_id)
            .order_by(desc(PriceAlert.created_at), desc(PriceAlert.id))
        )
        rows = result.all()
    return {"items": [{
        "id": alert.id, "app_id": int(game.app_id), "name": game.name,
        "target_cents": alert.target_cents, "enabled": alert.enabled,
        "triggered_at": alert.triggered_at.isoformat() if alert.triggered_at else None,
        "triggered_price_cents": alert.triggered_price_cents,
        "created_at": alert.created_at.isoformat() if alert.created_at else None,
    } for alert, game in rows]}


@router.post("/api/price-alerts")
async def create_price_alert(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        data = await request.json()
        app_id = int(data.get("app_id", 0))
        raw_price = Decimal(str(data.get("target_price", ""))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        target_cents = int((raw_price * 100).to_integral_value())
    except (ValueError, TypeError, InvalidOperation, AttributeError):
        return JSONResponse({"error": "Informe um AppID e um preço-alvo válido."}, status_code=400)
    if app_id <= 0 or target_cents <= 0 or target_cents > 100000000:
        return JSONResponse({"error": "AppID ou preço-alvo fora do intervalo permitido."}, status_code=400)
    async with SessionLocal() as session:
        game = await session.get(Game, app_id)
        if game is None:
            return JSONResponse({"error": "Jogo ainda não catalogado. Encontre-o primeiro em Ofertas ou Jogos."}, status_code=404)
        alert = PriceAlert(app_id=app_id, target_cents=target_cents, enabled=True)
        session.add(alert)
        await session.commit()
        await session.refresh(alert)
        alert_id = alert.id
    return {"ok": True, "id": alert_id, "app_id": app_id, "target_cents": target_cents}


@router.delete("/api/price-alerts/{alert_id}")
async def delete_price_alert(request: Request, alert_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        alert = await session.get(PriceAlert, alert_id)
        if alert is not None:
            await session.delete(alert)
            await session.commit()
    return {"ok": True, "id": alert_id}
