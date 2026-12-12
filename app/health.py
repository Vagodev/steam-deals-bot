import asyncio
import logging
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import text, select, desc
from app.db import SessionLocal
from app.config import settings
from app.discord_bot import bot
from app.models import OperationalEvent, OperationalAlert, OperationalAlertConfig, OperationalAlertRead

log = logging.getLogger(__name__)
router = APIRouter()
_started_at = datetime.now(timezone.utc)
_scan = {
    "running": False, "last_started_at": None, "last_completed_at": None,
    "last_duration_seconds": None, "last_found": 0, "last_sent": 0,
    "last_error": None, "last_skipped_at": None,
    "consecutive_errors": 0, "total_cycles": 0, "total_errors": 0,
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


def scan_skipped(duration):
    """Record lock contention without counting it as a completed scan."""
    _scan.update({
        "running": True,
        "last_skipped_at": datetime.now(timezone.utc).isoformat(),
        "last_duration_seconds": round(duration, 2),
    })


def scan_failed(error):
    _scan["running"] = True
    _scan["last_error"] = str(error)[:500]
    _scan["consecutive_errors"] += 1
    _scan["total_errors"] += 1


def scan_stopped():
    _scan["running"] = False


def scanner_is_stale(now, last_completed_at, last_started_at, process_started_at, stale_after_seconds):
    """Return true only when a scan has exceeded its deadline or never started."""
    reference = last_completed_at or last_started_at or process_started_at
    return (now - reference).total_seconds() > stale_after_seconds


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



async def _set_operational_alert(session, key, source, severity, message, active=True):
    alert = await session.scalar(select(OperationalAlert).where(OperationalAlert.alert_key == key))
    now = datetime.now(timezone.utc)
    if active:
        if alert is None:
            alert = OperationalAlert(alert_key=key, source=source, severity=severity, message=message,
                                     is_active=True, first_seen_at=now, last_seen_at=now)
            session.add(alert)
        else:
            was_inactive = not alert.is_active
            alert.source, alert.severity, alert.message = source, severity, message
            alert.is_active, alert.last_seen_at, alert.resolved_at = True, now, None
            if was_inactive:
                read_state = await session.scalar(select(OperationalAlertRead).where(OperationalAlertRead.alert_id == alert.id))
                if read_state is not None:
                    await session.delete(read_state)
    elif alert is not None and alert.is_active:
        alert.is_active, alert.resolved_at, alert.last_seen_at = False, now, now


async def operational_monitor_loop():
    """Evaluate operational thresholds periodically and resolve recovered alerts."""
    while True:
        try:
            db_ok = True
            try:
                async with SessionLocal() as probe:
                    await probe.execute(text("SELECT 1"))
            except Exception:
                db_ok = False
                log.exception("Monitor operacional: PostgreSQL indisponível.")
            async with SessionLocal() as session:
                config = await session.get(OperationalAlertConfig, 1)
                if config is None:
                    config = OperationalAlertConfig(id=1)
                    session.add(config)
                    await session.flush()
                now = datetime.now(timezone.utc)
                last = datetime.fromisoformat(_scan["last_completed_at"]) if _scan["last_completed_at"] else None
                stale_after = settings.scan_interval_seconds * config.scanner_stale_multiplier
                first_cycle_started = datetime.fromisoformat(_scan["last_started_at"]) if _scan["last_started_at"] else None
                # Do not flag a fresh process while the first scan is still pending.
                # If that first scan itself runs beyond the configured limit, flag it as stalled.
                scanner_stale = scanner_is_stale(now, last, first_cycle_started, _started_at, stale_after)
                await _set_operational_alert(
                    session, "scanner_stale", "scanner", "error",
                    "O scanner não concluiu um ciclo dentro do limite configurado.", scanner_stale
                )
                too_many_errors = _scan["consecutive_errors"] >= config.consecutive_error_threshold
                await _set_operational_alert(
                    session, "scanner_errors", "scanner", "error",
                    f"O scanner apresentou {_scan['consecutive_errors']} erros consecutivos.",
                    too_many_errors
                )
                discord_down = bool(settings.discord_token) and (
                    not bot.is_ready() and (now - _started_at).total_seconds() > config.discord_grace_seconds
                )
                await _set_operational_alert(
                    session, "discord_disconnected", "discord", "warning",
                    "O bot não está conectado ao Discord após o período de tolerância.",
                    discord_down
                )
                await _set_operational_alert(
                    session, "database_unavailable", "database", "critical",
                    "O PostgreSQL não respondeu ao teste de conectividade.", not db_ok
                )
                await session.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Falha ao avaliar alertas operacionais.")
        await asyncio.sleep(30)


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



@router.get("/api/admin-alerts")
async def admin_alerts_api(request: Request):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        config = await session.get(OperationalAlertConfig, 1)
        if config is None:
            config = OperationalAlertConfig(id=1)
            session.add(config)
            await session.commit()
        rows = (await session.execute(
            select(OperationalAlert, OperationalAlertRead.id)
            .outerjoin(OperationalAlertRead, OperationalAlertRead.alert_id == OperationalAlert.id)
            .order_by(OperationalAlert.is_active.desc(), desc(OperationalAlert.last_seen_at)).limit(100)
        )).all()
    return {
        "config": {
            "scanner_stale_multiplier": config.scanner_stale_multiplier,
            "consecutive_error_threshold": config.consecutive_error_threshold,
            "discord_grace_seconds": config.discord_grace_seconds,
        },
        "active_count": sum(1 for alert, _read_id in rows if alert.is_active),
        "items": [{
            "id": row.id, "source": row.source, "severity": row.severity,
            "message": row.message, "is_active": row.is_active, "is_read": read_id is not None,
            "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
            "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        } for row, read_id in rows],
    }


@router.post("/api/admin-alerts/{alert_id}/read")
async def mark_admin_alert_read(request: Request, alert_id: int):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        alert = await session.get(OperationalAlert, alert_id)
        if alert is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        read_state = await session.scalar(select(OperationalAlertRead).where(OperationalAlertRead.alert_id == alert_id))
        if read_state is None:
            session.add(OperationalAlertRead(alert_id=alert_id))
        await session.commit()
    return {"status": "read", "id": alert_id}


@router.post("/api/admin-alerts/read-all")
async def mark_all_admin_alerts_read(request: Request):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    async with SessionLocal() as session:
        rows = (await session.execute(
            select(OperationalAlert.id).outerjoin(
                OperationalAlertRead, OperationalAlertRead.alert_id == OperationalAlert.id
            ).where(OperationalAlertRead.id.is_(None))
        )).scalars().all()
        session.add_all(OperationalAlertRead(alert_id=alert_id) for alert_id in rows)
        await session.commit()
    return {"status": "read", "count": len(rows)}


@router.post("/api/admin-alerts/config")
async def update_admin_alert_config(request: Request):
    if not _auth(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        data = await request.json()
        multiplier = float(data.get("scanner_stale_multiplier", 2))
        errors = int(data.get("consecutive_error_threshold", 3))
        grace = int(data.get("discord_grace_seconds", 120))
        if not 1 <= multiplier <= 10 or not 1 <= errors <= 20 or not 30 <= grace <= 1800:
            raise ValueError("Limites fora da faixa permitida.")
    except (TypeError, ValueError):
        return JSONResponse({"error": "invalid_config", "message": "Use multiplicador de 1 a 10, erros de 1 a 20 e tolerância Discord de 30 a 1800 segundos."}, status_code=400)
    async with SessionLocal() as session:
        config = await session.get(OperationalAlertConfig, 1)
        if config is None:
            config = OperationalAlertConfig(id=1)
            session.add(config)
        config.scanner_stale_multiplier = multiplier
        config.consecutive_error_threshold = errors
        config.discord_grace_seconds = grace
        await session.commit()
    return {"status": "saved"}


@router.get("/admin-alerts", response_class=HTMLResponse)
async def admin_alerts_page(request: Request):
    if not _auth(request):
        from fastapi.responses import RedirectResponse
        return RedirectResponse("/login", status_code=303)
    from app.dashboard import shell, header
    body = header("admin-alerts") + """
<section><h1>Alertas administrativos</h1><div class="muted">Problemas ativos, recuperação automática e limites de detecção.</div></section>
<div class="stats"><div class="stat"><small>Alertas ativos</small><strong id="active-count">—</strong></div><div class="stat"><small>Histórico exibido</small><strong id="total-count">—</strong></div></div>
<section class="panel"><h2>Limites de detecção</h2><div class="filters">
<label>Scanner atrasado (múltiplos do intervalo)<input id="stale" type="number" min="1" max="10" step="0.5"></label>
<label>Erros consecutivos<input id="errors" type="number" min="1" max="20"></label>
<label>Tolerância Discord (segundos)<input id="grace" type="number" min="30" max="1800" step="30"></label>
<button class="btn primary" id="save">Salvar limites</button></div><div class="muted" id="save-status"></div></section>
<section class="panel" style="margin-top:16px"><div class="section-head"><h2>Ocorrências</h2><div><button class="btn" id="read-all">Marcar todas como lidas</button> <button class="btn" id="reload">Atualizar</button></div></div>
<div class="table-wrap"><table><thead><tr><th>Estado</th><th>Severidade</th><th>Origem</th><th>Descrição</th><th>Primeira ocorrência</th><th>Última atualização / resolução</th><th>Leitura</th></tr></thead><tbody id="alerts"></tbody></table></div></section>
<script>
const esc=s=>String(s??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date=s=>s?new Date(s).toLocaleString('pt-BR'):'—';
async function load(){
 const r=await fetch('/api/admin-alerts');if(!r.ok)throw Error();const d=await r.json();
 document.querySelector('#active-count').textContent=d.active_count;
 document.querySelector('#total-count').textContent=d.items.length;
 document.querySelector('#stale').value=d.config.scanner_stale_multiplier;
 document.querySelector('#errors').value=d.config.consecutive_error_threshold;
 document.querySelector('#grace').value=d.config.discord_grace_seconds;
 document.querySelector('#alerts').innerHTML=d.items.length?d.items.map(x=>'<tr><td>'+ (x.is_active?'ATIVO':'RESOLVIDO')+'</td><td>'+esc(x.severity.toUpperCase())+'</td><td>'+esc(x.source)+'</td><td>'+esc(x.message)+'</td><td>'+date(x.first_seen_at)+'</td><td>'+date(x.resolved_at||x.last_seen_at)+'</td><td>'+(x.is_read?'LIDO':'<button class="btn" data-read="'+x.id+'">Marcar como lido</button>')+'</td></tr>').join(''):'<tr><td colspan="7" class="empty">Nenhum alerta registrado.</td></tr>';
}
document.querySelector('#reload').onclick=()=>load().catch(()=>{});
document.querySelector('#read-all').onclick=async()=>{const r=await fetch('/api/admin-alerts/read-all',{method:'POST'});if(r.ok)load();};
document.querySelector('#alerts').addEventListener('click',async e=>{const b=e.target.closest('[data-read]');if(!b)return;b.disabled=true;const r=await fetch('/api/admin-alerts/'+b.dataset.read+'/read',{method:'POST'});if(r.ok)load();else b.disabled=false;});
document.querySelector('#save').onclick=async()=>{
 const payload={scanner_stale_multiplier:Number(document.querySelector('#stale').value),consecutive_error_threshold:Number(document.querySelector('#errors').value),discord_grace_seconds:Number(document.querySelector('#grace').value)};
 const r=await fetch('/api/admin-alerts/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
 document.querySelector('#save-status').textContent=r.ok?'Limites salvos.':'Não foi possível salvar. Verifique os valores.';
 if(r.ok)load();
};
load().catch(()=>document.querySelector('#alerts').innerHTML='<tr><td colspan="7" class="empty">Falha ao carregar alertas.</td></tr>');
</script>"""
    return HTMLResponse(shell("Alertas administrativos", body))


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
<header><div><div class="brand">🎮 STEAM <b>DEALS</b></div><div class="sub">Painel de ofertas · Região Brasil</div></div><nav class="nav"><a href="/">Visão geral</a><a href="/servers">Servidores</a><a href="/health">Saúde do sistema</a><a href="/operations">Logs operacionais</a><a href="/admin-alerts">Alertas admin</a><form method="post" action="/logout" style="display:inline"><button type="submit" style="background:none;border:0;color:var(--blue);font:inherit;cursor:pointer;padding:0">Sair</button></form></nav></header>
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


@router.get("/healthz")
async def railway_readiness_check():
    """Endpoint público mínimo para readiness do Railway, sem expor detalhes internos."""
    try:
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ok"}
