from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from starlette.status import HTTP_303_SEE_OTHER

from app.db import SessionLocal
from app.models import DashboardFavorite, Game

router = APIRouter()


def authenticated(request):
    return request.session.get("authenticated") is True


@router.get("/favorites", response_class=HTMLResponse)
async def favorites_page(request: Request):
    if not authenticated(request):
        return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    page = """<!doctype html><html lang="pt-br"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Favoritos · Steam Deals</title>
<style>
body{margin:0;padding:28px;background:#101820;color:#e8f0f5;font:15px system-ui}main{max-width:1000px;margin:auto}
a{color:#66c0f4;text-decoration:none}.nav{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:28px}
.nav a,.btn,input{padding:10px 13px;border:1px solid #2c4351;border-radius:9px;background:#182630;color:#e8f0f5}
.panel{background:#182630;border:1px solid #2c4351;border-radius:13px;padding:18px;margin:16px 0}
.muted{color:#91a6b3}.add{display:flex;gap:8px;flex-wrap:wrap}.add input{flex:1;min-width:180px}
.item{display:flex;align-items:center;gap:14px;padding:12px 0;border-bottom:1px solid #2c4351}
.item img{width:120px;height:56px;object-fit:cover;border-radius:5px}.item .name{flex:1;font-weight:700}
button{cursor:pointer}.remove{background:#39252a;border-color:#75404b}
@media(max-width:600px){body{padding:16px}.item img{width:82px;height:42px}}
</style><main><nav class="nav"><a href="/">Visão geral</a><a href="/offers">Ofertas</a><a href="/calendar">Calendário</a><a href="/games">Jogos</a><a href="/logout">Sair</a></nav>
<h1>★ Jogos favoritos</h1><p class="muted">Sua lista pessoal do painel, salva no banco de dados.</p>
<section class="panel"><form id="add" class="add"><input id="appid" type="number" min="1" placeholder="AppID do jogo na Steam" required><button class="btn" type="submit">Adicionar favorito</button></form><p id="message" class="muted"></p></section>
<section class="panel"><div id="items" class="muted">Carregando favoritos…</div></section>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){const r=await fetch('/api/favorites');if(!r.ok)throw Error();const d=await r.json();document.querySelector('#items').innerHTML=d.items.length?d.items.map(g=>'<div class="item"><img src="'+esc(g.image||'')+'" alt=""><div class="name"><a href="/game/'+g.app_id+'">'+esc(g.name)+'</a><div class="muted">AppID '+g.app_id+'</div></div><button class="btn remove" data-id="'+g.app_id+'">Remover</button></div>').join(''):'Nenhum favorito ainda. Adicione um AppID ou favorite pela página de um jogo.';}
document.querySelector('#add').addEventListener('submit',async e=>{e.preventDefault();const id=document.querySelector('#appid').value;const r=await fetch('/api/favorites/'+id,{method:'POST'});const d=await r.json();document.querySelector('#message').textContent=r.ok?'Jogo adicionado aos favoritos.':(d.error||'Não foi possível adicionar.');if(r.ok){document.querySelector('#appid').value='';load();}});
document.querySelector('#items').addEventListener('click',async e=>{if(e.target.matches('[data-id]')){await fetch('/api/favorites/'+e.target.dataset.id,{method:'DELETE'});load();}});
load().catch(()=>document.querySelector('#items').textContent='Erro ao carregar favoritos.');
</script></main></html>"""
    return HTMLResponse(page)


@router.get("/api/favorites")
async def list_favorites(request: Request):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        result = await session.execute(
            select(Game).join(DashboardFavorite, DashboardFavorite.app_id == Game.app_id)
            .order_by(Game.name.asc())
        )
        games = result.scalars().all()
    return {"items": [{"app_id": int(g.app_id), "name": g.name, "image": g.header_image,
                       "url": g.store_url} for g in games]}


@router.post("/api/favorites/{app_id}")
async def add_favorite(request: Request, app_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        game = await session.get(Game, app_id)
        if game is None:
            return JSONResponse({"error": "Jogo ainda não catalogado. Encontre-o primeiro em Ofertas ou Jogos."}, status_code=404)
        favorite = await session.get(DashboardFavorite, app_id)
        if favorite is None:
            session.add(DashboardFavorite(app_id=app_id))
            await session.commit()
    return {"ok": True, "app_id": app_id}


@router.delete("/api/favorites/{app_id}")
async def remove_favorite(request: Request, app_id: int):
    if not authenticated(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        favorite = await session.get(DashboardFavorite, app_id)
        if favorite is not None:
            await session.delete(favorite)
            await session.commit()
    return {"ok": True, "app_id": app_id}
