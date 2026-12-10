import logging
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import text, select, desc
from app.db import SessionLocal
from app.config import settings
from app.discord_bot import bot
from app.models import OperationalEvent

log = logging.getLogger(__name__)
router = APIRouter()
_started_at = datetime.now(timezone.utc)
_scan = {
    "running": False, "last_started_at": None, "last_completed_at": None,
    "last_duration_seconds": None, "last_found": 0, "last_sent": 0,
    "last_error": None, "consecutive_errors": 0, "total_cycles": 0,
    "total_errors": 0,
}


def scan_started():
    _scan["running"] = True
    _scan["last_started_at"] = datetime.now(timezone.utc).isoformat()


def scan_completed(result, duration):
    _scan.update({
        "running": True,
        "last_completed_at": datetime.now(timezone.utc).isoformat(),
        "last_duration_seconds": round(duration, 2),
        "last_found": int(result.get("found", 0)),
        "last_sent": int(result.get("sent", 0)),
        "last_error": None,
        "consecutive_errors": 0,
    })
    _scan["total_cycles"] += 1


def scan_failed(error):
    _scan["running"] = True
    _scan["last_error"] = str(error)[:500]
    _scan["consecutive_errors"] += 1
    _scan["total_errors"] += 1


def scan_stopped():
    _scan["running"] = False


def _auth(request):
    return request.session.get("authenticated") is True

async def record_operational_event(source, event_type, message, severity="info"):
    """Persist authored, non-sensitive summaries; never store raw exceptions."""
    try:
        async with SessionLocal() as session:
            session.add(OperationalEvent(
                source=str(source)[:30], event_type=str(event_type)[:50],
                message=str(message)[:300], severity=severity if severity in {"info", "warning", "error"} else "info",
            ))
            await session.commit()
    except Exception:
        log.exception("Não foi possível persistir evento operacional.")


@router.get("/api/operations/events")
async def operational_events_api(request: Request, limit: int = 100):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    limit = max(1, min(limit, 200))
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(OperationalEvent).order_by(desc(OperationalEvent.created_at), desc(OperationalEvent.id)).limit(limit)
        )).scalars().all()
    return {"items": [{
        "id": row.id, "severity": row.severity, "source": row.source,
        "event_type": row.event_type, "message": row.message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    } for row in rows]}


@router.get("/operations", response_class=HTMLResponse)
async def operational_events_page(request: Request):
    if not _auth(request):
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/login", status_code=303)
    from app.dashboard import shell, header
    body = header("operations") + """
<section><h1>Logs operacionais</h1><div class="muted">Histórico persistente de eventos do scanner e da conexão Discord.</div></section>
<div class="filters"><select id="severity"><option value="">Todos os níveis</option><option value="error">Erros</option><option value="warning">Avisos</option><option value="info">Informações</option></select><select id="source"><option value="">Todas as origens</option><option value="scanner">Scanner</option><option value="discord">Discord</option><option value="steam">Steam</option><option value="database">Banco de dados</option></select><button class="btn primary" id="refresh">Atualizar</button></div>
<div class="muted" id="event-count">Carregando eventos…</div><div class="table-wrap" style="margin-top:12px"><table><thead><tr><th>Data/hora</th><th>Nível</th><th>Origem</th><th>Evento</th><th>Descrição</th></tr></thead><tbody id="events"><tr><td colspan="5" class="empty">Carregando…</td></tr></tbody></table></div>
<div class="foot">Exibindo até 200 eventos mais recentes. Mensagens são resumos sanitizados; credenciais e exceções brutas não são armazenadas.</div>
<script>
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){
 const r=await fetch('/api/operations/events?limit=200');if(!r.ok)throw Error();
 const d=await r.json(),severity=document.querySelector('#severity').value,source=document.querySelector('#source').value;
 const items=d.items.filter(x=>(!severity||x.severity===severity)&&(!source||x.source===source));
 document.querySelector('#event-count').textContent=items.length+' eventos exibidos · '+d.items.length+' carregados';
 document.querySelector('#events').innerHTML=items.length?items.map(x=>'<tr><td class="muted">'+esc(x.created_at?new Date(x.created_at).toLocaleString('pt-BR'):'—')+'</td><td>'+esc(x.severity.toUpperCase())+'</td><td>'+esc(x.source)+'</td><td>'+esc(x.event_type)+'</td><td>'+esc(x.message)+'</td></tr>').join(''):'<tr><td colspan="5" class="empty">Nenhum evento encontrado para esses filtros.</td></tr>';
}
document.querySelector('#refresh').addEventListener('click',()=>load().catch(showError));
document.querySelector('#severity').addEventListener('change',()=>load().catch(showError));
document.querySelector('#source').addEventListener('change',()=>load().catch(showError));
function showError(){document.querySelector('#events').innerHTML='<tr><td colspan="5" class="empty">Não foi possível carregar os eventos.</td></tr>'}
load().catch(showError);
</script>"""
    return HTMLResponse(shell("Logs operacionais", body))


@router.get("/api/health")
async def health_api(request: Request):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    database = {"status": "ok", "latency_ms": None, "error": None}
    started = time.perf_counter()
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
        database["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    except Exception as exc:
        database.update({"status": "error", "error": str(exc)[:300]})
        log.exception("Health check: PostgreSQL indisponível")

    discord_status = "disabled" if not settings.discord_token else (
        "online" if bot.is_ready() else "connecting"
    )
    payload = {
        "status": "ok" if database["status"] == "ok" else "degraded",
        "uptime_seconds": int((datetime.now(timezone.utc) - _started_at).total_seconds()),
        "started_at": _started_at.isoformat(),
        "database": database,
        "discord": {
            "status": discord_status,
            "latency_ms": round(bot.latency * 1000, 2) if bot.is_ready() else None,
            "guild_count": len(bot.guilds) if bot.is_ready() else 0,
        },
        "scanner": {
            **_scan,
            "interval_seconds": settings.scan_interval_seconds,
            "next_cycle_in_seconds": max(
                0, settings.scan_interval_seconds - int(
                    (datetime.now(timezone.utc) - datetime.fromisoformat(
                        _scan["last_completed_at"]
                    )).total_seconds()
                )
            ) if _scan["last_completed_at"] else None,
        },
    }
    return payload


@router.get("/health", response_class=HTMLResponse)
async def health_page(request: Request):
    if not _auth(request):
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/login", status_code=303)
    body = """
<header><div><div class="brand">🎮 STEAM <b>DEALS</b></div><div class="sub">Painel de ofertas · Região Brasil</div></div><nav class="nav"><a href="/">Visão geral</a><a href="/servers">Servidores</a><a href="/health">Saúde do sistema</a><a href="/operations">Logs operacionais</a><a href="/logout">Sair</a></nav></header>
<section><h1>Saúde do sistema</h1><div class="muted">Estado operacional do Discord, scanner da Steam e PostgreSQL.</div></section>
<div class="stats" id="health-summary"><div class="stat"><small>Sistema</small><strong>—</strong></div><div class="stat"><small>Discord</small><strong>—</strong></div><div class="stat"><small>Scanner</small><strong>—</strong></div><div class="stat"><small>Banco de dados</small><strong>—</strong></div></div>
<div class="grid2">
<section class="panel"><h2>Scanner da Steam</h2><div class="history-list" id="scanner-details">Carregando…</div></section>
<section class="panel"><h2>Conectividade</h2><div class="history-list" id="connection-details">Carregando…</div></section>
</div><div class="foot" id="updated">Atualizando automaticamente a cada 15 segundos.</div>
<script>
const esc=s=>String(s??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtDate=s=>s?new Date(s).toLocaleString('pt-BR'):'Ainda não executado';
const fmtDuration=s=>s==null?'—':s+' s';
const statusLabel=s=>({ok:'Saudável',degraded:'Degradado',online:'Online',connecting:'Conectando',disabled:'Desativado',error:'Erro',running:'Executando',stopped:'Parado'}[s]||s);
const row=(k,v)=>'<div class="history-row"><span class="muted">'+k+'</span><strong>'+esc(v)+'</strong></div>';
async function refreshHealth(){
 const r=await fetch('/api/health');if(!r.ok)throw Error('Não foi possível consultar a saúde do sistema');
 const d=await r.json(),sc=d.scanner,db=d.database,dc=d.discord;
 const summary=[['Sistema',statusLabel(d.status)],['Discord',statusLabel(dc.status)],['Scanner',sc.running?'Executando':'Parado'],['Banco de dados',statusLabel(db.status)]];
 document.querySelector('#health-summary').innerHTML=summary.map(x=>'<div class="stat"><small>'+x[0]+'</small><strong>'+esc(x[1])+'</strong></div>').join('');
 document.querySelector('#scanner-details').innerHTML=[
 ['Último início',fmtDate(sc.last_started_at)],['Última conclusão',fmtDate(sc.last_completed_at)],
 ['Duração',fmtDuration(sc.last_duration_seconds)],['Próximo ciclo estimado',sc.next_cycle_in_seconds==null?'Aguardando primeiro ciclo':sc.next_cycle_in_seconds+' s'],
 ['Ofertas encontradas',sc.last_found],['Mensagens enviadas',sc.last_sent],
 ['Ciclos concluídos',sc.total_cycles],['Erros consecutivos',sc.consecutive_errors],
 ['Último erro',sc.last_error||'Nenhum']
 ].map(x=>row(x[0],x[1])).join('');
 document.querySelector('#connection-details').innerHTML=[
 ['Discord',statusLabel(dc.status)],['Latência Discord',dc.latency_ms==null?'—':dc.latency_ms+' ms'],
 ['Servidores Discord',dc.guild_count],['PostgreSQL',statusLabel(db.status)],
 ['Latência PostgreSQL',db.latency_ms==null?'—':db.latency_ms+' ms'],
 ['Tempo ativo',Math.floor(d.uptime_seconds/3600)+' h '+Math.floor(d.uptime_seconds%3600/60)+' min'],
 ['Intervalo do scanner',sc.interval_seconds+' s'],
 ['Erros totais do scanner',sc.total_errors]
 ].map(x=>row(x[0],x[1])).join('');
 document.querySelector('#updated').textContent='Última atualização: '+new Date().toLocaleTimeString('pt-BR')+' · Atualização automática a cada 15 segundos.';
}
refreshHealth().catch(()=>document.querySelector('#updated').textContent='Falha ao consultar o estado do sistema.');
setInterval(()=>refreshHealth().catch(()=>{}),15000);
</script>"""
    from app.dashboard import shell
    return HTMLResponse(shell("Saúde do sistema", body))
