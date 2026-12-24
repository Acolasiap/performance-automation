# -*- coding: utf-8 -*-
"""盯盘 + 卡死看门狗：等当前尾量补漏轮次结束 -> 用 DB pickup 池触发下一轮 -> 等下一轮结束。

P0-3：run.status=running 但 idle_ms 超过阈值（渲染进程 OOM/驱动停摆）时，
经客服页 CDP 命中 shell 代理发 window {action:'close',force:true} + {action:'open'} 重建隐藏窗口；
若仍不恢复，则停 run 并断点重触发，避免假活 run 永久挡住串联。
"""
import json, time, urllib.request, urllib.error, sqlite3, datetime

TOKEN = json.load(open(r'C:/Users/Administrator/AppData/Local/芝麻助手/api_token.json', encoding='utf-8'))['token']
DB = r'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite'
IDLE_STALL_MS = 180000          # 3 分钟无 step 视为卡死
RECOVER_RETRY_LIMIT = 3         # 最多重建窗口次数（每轮）
RECOVER_WAIT_S = 60             # 每次重建后观察 60s
WATCHLOG = r'D:/upgrade_343/watch_and_chain_pickup.log'


def call(path, body=None):
    req = urllib.request.Request(
        'http://127.0.0.1:9900' + path,
        data=(json.dumps(body).encode() if body is not None else None),
        headers={'Content-Type': 'application/json', 'X-Zhima-Token': TOKEN},
        method='POST' if body is not None else 'GET')
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {'ok': False, 'error': 'HTTP %d' % e.code}
    except Exception as e:
        return {'ok': False, 'error': type(e).__name__ + ' ' + str(e)[:100]}


def now():
    return datetime.datetime.now().strftime('%m-%d %H:%M:%S')


def log(msg):
    line = '[%s] %s' % (now(), msg)
    print(line, flush=True)
    try:
        with open(WATCHLOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def run_brief(run):
    if not run:
        return 'run=None'
    p = run.get('progress') or {}
    q = run.get('queued') or {}
    s = run.get('stats') or {}
    return 'id=%s status=%s handled=%s/%s idle_ms=%s queued(screen=%s search=%s msgs=%s) hit=%s inv=%s skip=%s reg=%s' % (
        run.get('run_id'), run.get('status'), p.get('handled'), p.get('target'), run.get('idle_ms'),
        q.get('screen'), q.get('search'), q.get('messages'),
        s.get('hit'), s.get('invalid'), s.get('skipped'), s.get('registered'))


def watchdog(run, recover_left):
    """检测假活 run（idle_ms 超阈值），重建窗口或断点重触发；返回 (run, recover_left)。"""
    if not run or run.get('status') != 'running':
        return run, recover_left
    idle = int(run.get('idle_ms') or 0)
    if idle < IDLE_STALL_MS:
        return run, recover_left
    rid = run.get('run_id')
    log('WATCHDOG: %s idle_ms=%d 超过阈值，触发窗口自愈（剩余 %d 次）' % (rid, idle, recover_left))
    if recover_left > 0:
        # 必须经客服页 CDP 请求 localhost:9900 才能命中 Electron shell 的 installLocalApiProxy；
        # 直接打 pyrt 9900 只会转发 JSON、不会真重建窗口。
        import subprocess
        def shell_window(body):
            try:
                p = subprocess.run(['node', r'D:/upgrade_343/cdp_shell_request.js', json.dumps(body)],
                                   capture_output=True, text=True, timeout=30)
                return (p.stdout or p.stderr).strip()[:260]
            except Exception as e:
                return 'CDP_ERR ' + type(e).__name__ + ' ' + str(e)[:120]
        c1 = shell_window({'action': 'close', 'force': True})
        time.sleep(2)
        c2 = shell_window({'action': 'open'})
        log('WATCHDOG recover(shell force close + open) -> %s / %s' % (c1, c2))
        recover_left -= 1
        deadline = time.time() + RECOVER_WAIT_S
        while time.time() < deadline:
            time.sleep(6)
            st = call('/proxy/claim-auto/status')
            r2 = st.get('run') if st.get('ok') else None
            if not r2 or r2.get('status') != 'running' or int(r2.get('idle_ms') or 0) < idle:
                log('WATCHDOG: 恢复成功 -> %s' % run_brief(r2))
                return r2, recover_left
        log('WATCHDOG: 窗口重建后仍无 step（%s），继续下一级处理' % rid)
    # 停掉假活 run，避免挡住串联；状态已落 SQLite，下一轮可断点续跑
    stop = call('/proxy/claim-auto/stop', {})
    log('WATCHDOG stop -> %s' % str(stop)[:260])
    time.sleep(3)
    return call('/proxy/claim-auto/status').get('run'), 0


def wait_run_end(label, expected_id=None, watchdog_enabled=True):
    last_print = 0
    recover_left = RECOVER_RETRY_LIMIT
    while True:
        st = call('/proxy/claim-auto/status')
        if not st.get('ok'):
            log('status error: %s' % str(st)[:150])
            time.sleep(5)
            continue
        run = st.get('run')
        if expected_id and run and run.get('run_id') != expected_id:
            log('%s: 轮次已切换为 %s，认为原轮结束' % (label, run.get('run_id')))
            return run
        if not run or run.get('status') != 'running':
            log('%s: run ended: %s' % (label, run_brief(run)))
            return run
        if watchdog_enabled:
            run, recover_left = watchdog(run, recover_left)
            if not run or run.get('status') != 'running':
                log('%s: watchdog 后 run 结束: %s' % (label, run_brief(run)))
                return run
        if time.time() - last_print > 300:
            log('%s heartbeat: %s' % (label, run_brief(run)))
            last_print = time.time()
        time.sleep(8)


# ---------- 1. 等当前轮结束（含卡死看门狗） ----------
log('watching current run...')
wait_run_end('current', watchdog_enabled=True)

time.sleep(3)
c = sqlite3.connect(DB, timeout=15)
print('[%s] pool statuses: %s' % (now(), c.execute("select status,count(*) from auto_customers group by status").fetchall()), flush=True)
pickup_n = c.execute("select count(*) from auto_customers where status='pickup'").fetchone()[0]
c.close()

# ---------- 2. 触发下一轮（DB pickup 池） ----------
new_id = None
for attempt in range(20):
    st = call('/proxy/claim-auto/status')
    if st.get('run') and st['run'].get('status') == 'running':
        time.sleep(8)
        continue
    resp = call('/proxy/claim-auto/recheck', {'scope': 'pickup', 'candidates': []})
    log('recheck attempt %d -> %s' % (attempt, str(resp)[:300]))
    if resp.get('ok') or resp.get('run_id'):
        new_id = resp.get('run_id') or resp.get('run', {}).get('run_id')
        if new_id:
            break
    time.sleep(10)

if not new_id:
    log('FAILED to start next pickup run; pickup pool=%d' % pickup_n)
    raise SystemExit(1)

log('started next run %s (pickup pool %d)' % (new_id, pickup_n))

# ---------- 3. 等下一轮结束（含看门狗） ----------
wait_run_end('next', expected_id=new_id, watchdog_enabled=True)

c = sqlite3.connect(DB, timeout=15)
print('[%s] final pool: %s' % (now(), c.execute("select status,count(*) from auto_customers group by status").fetchall()), flush=True)
c.close()
log('watcher done')
