from fastapi import APIRouter, Request, Form
from html import escape
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from starlette.status import HTTP_303_SEE_OTHER
from app.config import settings
from app.db import SessionLocal
from app.models import Game
from app.repository import latest_offers, stats

router = APIRouter()

def money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def page(title, body):
    return f"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{title} - Steam Deals Bot</title><style>
    :root{{--bg:#0b1220;--panel:#111c2e;--muted:#91a4bd;--text:#eef5ff;--accent:#66c0f4;--green:#75d69c}}
    *{{box-sizing:border-box}}body{{margin:0;background:radial-gradient(circle at top,#162b45,var(--bg) 48%);color:var(--text);font:15px Inter,system-ui,Arial}}
    .wrap{{max-width:1120px;margin:38px auto;padding:0 18px}}.nav{{display:flex;justify-content:space-between;align-items:center;margin-bottom:28px}}
    .brand{{font-weight:800;font-size:22px}}.brand span{{color:var(--accent)}}.panel,.stat,.offer{{background:rgba(17,28,46,.94);border:1px solid #263a54;border-radius:16px;padding:18px;box-shadow:0 12px 35px #0003}}
    .stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:18px 0 24px}}.stat small{{color:var(--muted)}}.stat strong{{display:block;font-size:30px;margin-top:8px}}
    .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:14px}}.offer{{display:flex;gap:14px;min-height:126px}}
    .offer img{{width:112px;height:66px;object-fit:cover;border-radius:9px;background:#223}}.offer h3{{font-size:15px;margin:0 0 7px}}.muted{{color:var(--muted);font-size:13px}}
    .price{{color:var(--green);font-size:20px;font-weight:800;margin-top:7px}}.tag{{display:inline-block;background:#173e35;color:#8ff0bd;border-radius:99px;padding:4px 8px;font-size:11px;font-weight:700}}
    a{{color:var(--accent);text-decoration:none}}a:hover{{text-decoration:underline}}input,button{{padding:12px;border-radius:9px;border:1px solid #38506d;background:#0b1728;color:var(--text)}}
    button{{background:#17628c;border:0;font-weight:700;cursor:pointer}}.login{{max-width:420px;margin:12vh auto}}.row{{display:flex;gap:8px;align-items:center;flex-wrap:wrap}}
    @media(max-width:650px){{.stats{{grid-template-columns:1fr}}.nav{{align-items:flex-start;gap:10px;flex-direction:column}}}}
    </style></head><body><div class="wrap"><div class="nav"><div class="brand">🎮 Steam <span>Deals</span> Bot</div><div class="muted">Steam Brasil · Painel administrativo</div></div>{body}</div></body></html>"""

def auth(request):
    return request.session.get("authenticated") is True

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if auth(request): return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    return HTMLResponse(page("Login", """<div class="panel login"><h2>Entrar no painel</h2><p class="muted">Administração do Steam Deals Bot</p>
    <form method="post" action="/login"><p><input name="username" placeholder="Usuário" required style="width:100%"></p>
    <p><input name="password" type="password" placeholder="Senha" required style="width:100%"></p><button style="width:100%">Entrar</button></form></div>"""))

@router.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if username == settings.dashboard_username and password == settings.dashboard_password:
        request.session["authenticated"] = True
        return RedirectResponse("/", status_code=HTTP_303_SEE_OTHER)
    return HTMLResponse(page("Login", '<div class="panel login"><h2>Credenciais inválidas</h2><a href="/login">Tentar novamente</a></div>'), status_code=401)

@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)

@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    if not auth(request): return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    async with SessionLocal() as s:
        summary = await stats(s)
        rows = await latest_offers(s, 40)
    cards = []
    for offer, game in rows:
        cards.append(f"""<div class="offer"><img src="{game.header_image or ''}" alt=""><div>
        <h3><a href="{game.store_url}" target="_blank" rel="noopener">{escape(game.name)}</a></h3><span class="tag">{offer.discount_percent}% OFF</span>
        <div class="price">{money(offer.final_cents)}</div><div class="muted">Antes: {money(offer.original_cents)} · {offer.observed_at:%d/%m/%Y %H:%M}</div></div></div>""")
    body = f"""<div class="row" style="justify-content:space-between"><h1>Visão geral</h1><span><a href="/games">Jogos</a> · <a href="/logout">Sair</a></span></div>
    <div class="stats"><div class="stat"><small>Jogos catalogados</small><strong>{summary['games']}</strong></div>
    <div class="stat"><small>Ofertas registradas</small><strong>{summary['offers']}</strong></div>
    <div class="stat"><small>Notificações enviadas</small><strong>{summary['notifications']}</strong></div></div>
    <h2>Ofertas observadas recentemente</h2><div class="grid">{''.join(cards) or '<div class="panel">Nenhuma oferta registrada ainda. Aguarde o primeiro ciclo.</div>'}</div>
    <p class="muted" style="margin-top:24px">Histórico e menores preços são baseados nas observações desde a instalação.</p>"""
    return HTMLResponse(page("Dashboard", body))

@router.get("/games", response_class=HTMLResponse)
async def games(request: Request):
    if not auth(request): return RedirectResponse("/login", status_code=HTTP_303_SEE_OTHER)
    async with SessionLocal() as s:
        result = await s.execute(select(Game).order_by(Game.name).limit(300))
        rows = result.scalars().all()
    lis = "".join(f'<li><a href="{g.store_url}" target="_blank" rel="noopener">{escape(g.name)}</a> <span class="muted">({g.app_id})</span></li>' for g in rows)
    return HTMLResponse(page("Jogos", f'<div class="row"><h1>Jogos catalogados</h1><a href="/">Voltar</a></div><div class="panel"><ol>{lis}</ol></div>'))

@router.get("/health")
async def health():
    return {"status": "ok"}
