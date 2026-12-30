"""Self-hosted application component."""
import fcntl
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

def _run_from_active_release():
    """The existing timer enters the checkout. Run its verified release even during deploy."""
    root = Path(__file__).resolve().parents[2]
    releases = root / "data/web_releases"
    current = releases / "current"
    if root.parent.name == "web_releases" or not current.is_symlink():
        return
    release = current.resolve(strict=True)
    if release.parent != releases.resolve() or not (release / ".ready").is_file():
        raise RuntimeError("У таймера нет подтверждённого активного релиза")
    os.chdir(release)
    os.execve(sys.executable, [sys.executable, "-m", "tools.ai_tasks.run", *sys.argv[1:]],
              {**os.environ, "PYTHONPATH": str(release)})


if __name__ == "__main__":
    _run_from_active_release()


import stometric.web              
from stometric import ai_tasks, task_stop
from stometric.config import today_msk
from stometric.db import connect

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data/ai_tasks_work"
START_MSK = (9, 40)
REBUILD_UNTIL_H = 18
MSK = timezone(timedelta(hours=3))
                                                                       
                                                                            
SHOP_WORKERS = 4


def log(*a):
    print(f"[{datetime.now(MSK):%d.%m %H:%M:%S}]", *a, flush=True)


def parse(text: str) -> dict:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise RuntimeError("в ответе нет JSON")
    return json.loads(text[a:b + 1])


def build(c, shop: int, run_id: int, day) -> dict:
    from stometric import platform_agents
    request = c.execute("SELECT requested_by,request_key FROM ai_task_runs WHERE id=%s AND account_id=%s AND day=%s",
                        (run_id, shop, day)).fetchone()
    actor = request["requested_by"] if request else None
    scheduled = bool(request and actor is None)
    if not ai_tasks.is_enabled(c, shop):
        raise ValueError('Блок задач магазина выключен; новые задачи не создавались')
    from stometric.entry_coverage import report_present
    y = day - timedelta(days=1)
    platform = ai_tasks.marketplace(c, shop)
    if platform not in ("wb", "ozon"):
        raise ValueError("Разбор этой площадки пока не поддерживается")
    source_state = None
    if platform == "ozon":
        from stometric.ozon_task_data import coverage
        source_state = coverage(c, shop, y)
        if not source_state["ready"]:
            raise ValueError("Нет воронки Ozon за " + y.isoformat() + "; прежние задачи сохранены")
    entry_ok = report_present(c, shop, y) if platform == "wb" else None
    if platform == 'wb' or (request and request.get('request_key')):
        from stometric.kit_analytics import source_coverage
        source_state = source_coverage(c, shop, platform, y)
        if not source_state.get('ready'):
            raise ValueError('Источники для порученного разбора неполны; прежние задачи сохранены')
    if source_state is not None:
        c.execute("UPDATE ai_task_runs SET entry_ok=%s, data_coverage=%s::jsonb WHERE id=%s",
                  (entry_ok, json.dumps(source_state, ensure_ascii=False, default=str), run_id))
    else:
                                                                                  
        c.execute("UPDATE ai_task_runs SET entry_ok=%s WHERE id=%s", (entry_ok, run_id))
    c.commit()
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = WORK / f"brief_{shop}_{day:%Y%m%d}_{run_id}.txt"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        subprocess.run([sys.executable, "tools/ai_tasks/brief_ozon.py" if platform == "ozon" else "tools/ai_tasks/brief.py", str(shop), day.isoformat()], cwd=ROOT, stdout=fh,
                       env={**os.environ, "PYTHONPATH": "."}, timeout=1800, check=True)
    brief = path.read_text(encoding="utf-8")
    acc = c.execute("SELECT coalesce(title, name) t FROM accounts WHERE id=%s", (shop,)).fetchone()["t"]
    c.commit()                                                              
    from stometric import aireport
    with __import__('stometric.private_ai', fromlist=['scheduled_ai']).scheduled_ai(c):
        api_key = aireport.shop_key(c, shop, actor)
    if not api_key:
        raise ValueError('Нет доступа к выбранному маршруту ИИ кабинета')
    t0 = time.time()
    from tools.ai_tasks.codex_run import analyze
    agent = None
    try:
        with platform_agents.execution(
            shop, 'home', 'home', actor_id=actor, scheduled=scheduled,
            reference=f'ai_task_runs:{run_id}', lane='home', period=day,
            specialist_roles=('ads', 'funnel', 'review'),
        ) as agent:
            res = analyze(brief, f"Разбор {platform}. Кабинет: {acc} (shop {shop}). Задачи на {day:%d.%m.%Y} (разбор дня {y:%d.%m.%Y}). "
                         "Ответ — только JSON по формату правил.", marketplace=platform, api_key=api_key,
                         specialist_scope=platform_agents.specialist)
            out, note = save_result(c, shop, run_id, day, platform, brief, res)
            agent.result({'run_id': run_id, 'saved': out['saved'], 'dropped': len(out['dropped'])})
    except Exception as error:
        if agent is not None and agent.uncertain is True:
            raise RuntimeError('uncertain model execution: ' + type(error).__name__) from error
        raise
    log(shop, f"готово за {time.time() - t0:.0f} с:", note[:300])
    return out


def save_result(c, shop, run_id, day, platform, brief, res):
    data = parse(str(res.get("result") or ""))
    try:
        out = ai_tasks.load(c, shop, day, run_id, data, brief, platform=platform)
    except ValueError:
                                                                              
        raise
    except Exception as error:
        raise RuntimeError('uncertain task persistence: ' + type(error).__name__) from error
    try:
        model = f"ИИ {res['model']}, этапов: {int(res.get('num_turns', 4))}"
        note = f"задач {out['saved']}" + (f", отброшено {len(out['dropped'])} (числа не из досье): " + json.dumps(out["dropped"], ensure_ascii=False)[:1500]
                                          if out["dropped"] else "")
        c.execute("""UPDATE ai_task_runs SET status='ok', finished_at=now(), summary=%s, model=%s, error=%s WHERE id=%s""",
                  (str(data.get("summary") or "")[:2000], model, note, run_id))
        c.commit()
    except Exception as error:
                                                                           
                                                              
        raise RuntimeError('uncertain task completion: ' + type(error).__name__) from error
    return out, note


def claim_run(c, s, day, now, *, force=False, retry_interrupted=False):
    """One short transaction shared with UI/Kit enqueue; never holds a lock over inference."""
    from stometric import analytics_requests
    analytics_requests.lock_queue(c, 'tasks', s)
    last = c.execute("""SELECT * FROM ai_task_runs WHERE account_id=%s
        AND (day=%s OR (day<%s AND status='requested'))
        ORDER BY (status='requested') DESC, id DESC LIMIT 1""", (s, day, day)).fetchone()
    if last and last['status'] == 'requested':
        day = last['day']
    y = day - timedelta(days=1)
    from stometric.entry_coverage import report_present
    platform = ai_tasks.marketplace(c, s)
    entry_now = report_present(c, s, y) if platform == "wb" else False
    attempt = ai_tasks.latest_attempt(c, s)
    new_day = task_stop.independent_day(c, s, attempt, day)
    recovery_sources = None
    if new_day or (platform == 'wb' and (force or not last or last['status'] in ('error','requested'))):
        from stometric.kit_analytics import source_coverage
        recovery_sources = source_coverage(c, s, platform, y)
        if not recovery_sources.get('ready'):
            c.commit()
            return None
    if ai_tasks.retry_needs_review(attempt) and not retry_interrupted and not new_day:
        log(s, "прерванный разбор требует выяснения причины и явного разрешения; автоматический повтор отключён")
        c.commit()
        return None
    if attempt and attempt["status"] == "running" and (not last or last["id"] != attempt["id"]) and not new_day:
        log(s, "есть незавершённый разбор; перед новым запуском проверьте причину остановки")
        c.commit()
        return None
    if force and last and last["status"] == "running":
        log(s, "есть незавершённый разбор; перед повтором проверьте причину остановки")
        c.commit()
        return None
    oz_improved = False
    if platform == "ozon" and last and last["status"] == "ok":
        from stometric.ozon_task_data import coverage
        current = coverage(c, s, y)
        previous = last.get("data_coverage") or {}
                                                                                              
        oz_improved = any(set(v.get(field, [])) - set(previous.get("sources", {}).get(k, {}).get(field, []))
                          for k, v in current.get("sources", {}).items()
                          for field in ("days", "days_basic", "days_full"))
                                                                                                                                          
                              
    n_runs = c.execute("""SELECT count(*) n FROM ai_task_runs WHERE account_id=%s AND day=%s AND status <> 'requested'
                          AND coalesce(error, '') NOT ILIKE '%%limit%%'""", (s, day)).fetchone()["n"]
    why = None
    if last and last["status"] == "requested":
        why = "по кнопке"
    elif force:
        why = "вручную"
    elif (now.hour, now.minute) < START_MSK:
        c.commit()
        return None
    elif not last:
        why = "утренний разбор"
    elif last["status"] == "ok" and last["entry_ok"] is False and entry_now and now.hour < REBUILD_UNTIL_H:
        why = "появились точки входа за вчера"
    elif oz_improved and n_runs < 3 and now.hour < REBUILD_UNTIL_H:
        why = "появились недостающие данные Ozon"
    elif last["status"] == "error" and n_runs < 3 and last["started_at"] < datetime.now(timezone.utc) - timedelta(minutes=30):
        why = "повтор после ошибки"
    elif last["status"] == "running" and last["started_at"] < datetime.now(timezone.utc) - timedelta(hours=2):
        c.execute("UPDATE ai_task_runs SET status='error', error='прервано' WHERE id=%s", (last["id"],))
        c.commit()
        return None
    if not why:
        c.commit()
        return None
    if new_day:
        task_stop.close_stopped(c, attempt)
    if last and last["status"] == "requested":
        claimed = c.execute("UPDATE ai_task_runs SET status='running', started_at=now() WHERE id=%s AND status='requested' RETURNING id", (last['id'],)).fetchone()
        if not claimed:
            c.commit()
            return None
        rid = claimed['id']
    else:
        rid = c.execute("INSERT INTO ai_task_runs(account_id, day) VALUES (%s, %s) RETURNING id", (s, day)).fetchone()["id"]
    if recovery_sources:
        c.execute("UPDATE ai_task_runs SET data_coverage=%s::jsonb WHERE id=%s",
                  (json.dumps(recovery_sources, default=str, ensure_ascii=False), rid))
    c.commit()
    return rid, why, day

@contextmanager
def worker_lock(path, mode):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def shop_worker(shop):
    """Keep live runs distinct from abandoned database rows across processes."""
    return worker_lock(WORK / f"run_{shop}.lock", fcntl.LOCK_EX)


def run_shop(shop, day, now, *, force=False, retry_interrupted=False):
    with shop_worker(shop) as available:
        if not available:
            return
        with connect() as connection:
            try:
                ai_tasks.check(connection, shop)
                connection.commit()
            except Exception as error:                
                connection.rollback()
                log(shop, "автоотметки: ошибка", type(error).__name__)
            claim = claim_run(connection, shop, day, now, force=force, retry_interrupted=retry_interrupted)
            if claim is None:
                return
            run_id, why, run_day = claim
            log(shop, "разбор:", why, f"#{run_id} [parallel]")
            try:
                return build(connection, shop, run_id, run_day)
            except Exception as exc:                
                connection.rollback()
                error = ('uncertain execution: ' + type(exc).__name__
                         if isinstance(exc, (MemoryError, TimeoutError, subprocess.TimeoutExpired))
                         else str(exc)[:2000])
                                                                            
                                                                              
                connection.execute("""UPDATE ai_task_runs SET status='error', finished_at=now(), error=%s
                    WHERE id=%s AND status='running'""", (error, run_id))
                connection.commit()
                log(shop, "ошибка разбора:", type(exc).__name__)


def run_batch(shops, day, now, *, force=False, retry_interrupted=False):
    if not shops:
        return
                                                                          
                                                                              
    with worker_lock(WORK / "run.lock", fcntl.LOCK_SH) as available:
        if not available:
            return
        with ThreadPoolExecutor(max_workers=min(SHOP_WORKERS, len(shops)), thread_name_prefix='ai-home') as workers:
            pending = {workers.submit(run_shop, shop, day, now, force=force, retry_interrupted=retry_interrupted): shop
                       for shop in shops}
            for future in as_completed(pending):
                try:
                    future.result()
                except Exception as error:                
                    log(pending[future], "исполнитель остановлен:", type(error).__name__)


def main():
    args = sys.argv[1:]
    only = int(args[args.index("--shop") + 1]) if "--shop" in args else None
    force = "--force" in args
    retry_interrupted = "--retry-interrupted" in args
    if retry_interrupted and (not force or only is None):
        raise ValueError("--retry-interrupted требует --shop N --force после выяснения причины и разрешения на повтор")
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect() as connection:
        shops = [shop for shop in ai_tasks.enabled_shops(connection) if only is None or shop == only]
    run_batch(shops, today_msk(), datetime.now(MSK), force=force, retry_interrupted=retry_interrupted)


if __name__ == "__main__":
    main()
