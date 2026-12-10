from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import Game

router = APIRouter()


@router.get("/game/{app_id}", response_class=HTMLResponse)
async def game_history_page(request: Request, app_id: int):
    if request.session.get("authenticated") is not True:
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    async with SessionLocal() as session:
        game = await session.scalar(select(Game).where(Game.app_id == app_id))
    if game is None:
        return HTMLResponse("<h1>Jogo não encontrado</h1><a href='/offers'>Voltar às ofertas</a>", status_code=404)

    name = escape(game.name)
    image = escape(game.header_image or "")
    store_url = escape(game.store_url)
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__NAME__ · Steam Deals</title>
<style>
body{margin:0;background:#101820;color:#e8f0f5;font:15px system-ui;padding:28px}
main{max-width:1100px;margin:auto}a{color:#66c0f4}.muted{color:#91a6b3}
nav{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:28px}
nav a{padding:9px 13px;border:1px solid #2c4351;border-radius:9px;text-decoration:none}
.panel{background:#182630;border:1px solid #2c4351;border-radius:13px;padding:20px;margin:16px 0}
.game{display:flex;gap:16px;align-items:center}.game img{width:184px;max-width:35%;border-radius:8px}
svg{width:100%;height:auto;min-height:180px}.history{display:grid;gap:8px}
.entry{display:flex;justify-content:space-between;border-bottom:1px solid #2c4351;padding:9px 0}
@media(max-width:600px){body{padding:16px}.game img{width:110px}}
</style><main><nav><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/favorites">★ Favoritos</a><a href="/logout">Sair</a></nav>
<section class="panel game"><img src="__IMAGE__" alt=""><div><h1>__NAME__</h1><p class="muted">AppID __APPID__</p><a href="__STORE__" target="_blank" rel="noopener">Abrir na Steam ↗</a><p><a href="/alerts?app_id=__APPID__">◉ Criar alerta de preço para este jogo</a></p><p><button id="favorite" type="button">☆ Adicionar aos favoritos</button></p></div></section>
<section class="panel"><h2>Histórico de preços observado</h2><p class="muted">Registros coletados pelo bot. Não representam o histórico completo da Steam.</p>
<div id="summary" class="muted">Carregando observações…</div><svg id="chart" viewBox="0 0 900 310" role="img" aria-label="Gráfico de evolução do preço"></svg><div id="entries" class="history"></div></section>
<script>
const appId=__APPID__;
const favoriteButton=document.querySelector('#favorite');
async function refreshFavorite(){const r=await fetch('/api/favorites');if(!r.ok)return;const d=await r.json();const saved=d.items.some(g=>g.app_id===appId);favoriteButton.textContent=saved?'★ Remover dos favoritos':'☆ Adicionar aos favoritos';favoriteButton.dataset.saved=saved?'1':'0';}
favoriteButton.addEventListener('click',async()=>{const method=favoriteButton.dataset.saved==='1'?'DELETE':'POST';const r=await fetch('/api/favorites/'+appId,{method});if(r.ok)refreshFavorite();});
refreshFavorite();
const money=v=>'R$ '+(Number(v||0)/100).toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
fetch('/api/history/'+appId).then(r=>r.json()).then(d=>{
const rows=d.observations||[];
if(!rows.length){document.querySelector('#summary').textContent='Ainda não há observações de preço para este jogo.';return;}
const prices=rows.map(x=>x.final_cents),min=Math.min(...prices),max=Math.max(...prices);
document.querySelector('#summary').textContent=rows.length+' observações · menor preço observado: '+money(min)+' · maior preço observado: '+money(max);
const W=900,H=310,L=100,R=20,T=20,B=45;
const x=i=>L+(rows.length<2?0:i*(W-L-R)/(rows.length-1));
const y=v=>T+(max===min?(H-T-B)/2:(max-v)*(H-T-B)/(max-min));
const points=rows.map((v,i)=>x(i)+','+y(v.final_cents)).join(' ');
const labels=[min,(min+max)/2,max];
const axis=labels.map(v=>'<text x="5" y="'+(y(v)+4)+'" fill="#91a6b3" font-size="12">'+money(v)+'</text>').join('');
const circles=rows.map((v,i)=>'<circle cx="'+x(i)+'" cy="'+y(v.final_cents)+'" r="4" fill="#9bdc5b"><title>'+money(v.final_cents)+' · '+new Date(v.observed_at).toLocaleString('pt-BR')+'</title></circle>').join('');
document.querySelector('#chart').innerHTML='<line x1="'+L+'" y1="'+T+'" x2="'+L+'" y2="'+(H-B)+'" stroke="#526977"/><line x1="'+L+'" y1="'+(H-B)+'" x2="'+(W-R)+'" y2="'+(H-B)+'" stroke="#526977"/>'+axis+'<polyline points="'+points+'" fill="none" stroke="#66c0f4" stroke-width="3" stroke-linejoin="round"/>'+circles;
document.querySelector('#entries').innerHTML=rows.slice(-12).reverse().map(v=>'<div class="entry"><span>'+new Date(v.observed_at).toLocaleString('pt-BR')+'</span><strong>'+money(v.final_cents)+'</strong></div>').join('');
}).catch(()=>document.querySelector('#summary').textContent='Não foi possível carregar o histórico.');
</script></main></html>"""
    page = (page.replace("__NAME__", name).replace("__IMAGE__", image)
            .replace("__APPID__", str(app_id)).replace("__STORE__", store_url))
    return HTMLResponse(page)
