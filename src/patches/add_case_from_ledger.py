# -*- coding: utf-8 -*-
"""人工触发：输入设备号 → 从本机台账取该单截图 → AI读图 → 写入云端案例库(guidance_cases)。
用法: python add_case_from_ledger.py <设备号> [订单号]
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import sys, os, json, sqlite3, base64, urllib.request, urllib.error
from patch_io import env_path

LEDGER = env_path('LEDGER', r'C:/Users/Administrator/AppData/Roaming/own-workbench/data/workbench.sqlite3')
SHOT_DIR = env_path('SHOT_DIR', r'C:/Users/Administrator/AppData/Roaming/own-workbench/data/claim_screenshots')
EP = 'https://performance-case-library.app.workbuddy.host'
PK = 'wbpk_wmgtIgB5meuQf8iGvpvHcE_2YzjsRSWMs7QYTnW7JbpKF036qsW2yyP'
HDR = {'x-wb-webapp-access-key': PK, 'Content-Type': 'application/json'}

def get_ledger_shot(device, order=None):
    c = sqlite3.connect(f'file:{LEDGER}?mode=ro', uri=True)
    if order:
        r = c.execute("""SELECT device_no,order_no,evidence FROM claim_candidates
            WHERE (device_no=? OR order_no=?) AND evidence LIKE '%screenshots%'
            ORDER BY created_at DESC LIMIT 1""", (device, order)).fetchone()
    else:
        r = c.execute("""SELECT device_no,order_no,evidence FROM claim_candidates
            WHERE device_no=? AND evidence LIKE '%screenshots%'
            ORDER BY created_at DESC LIMIT 1""", (device,)).fetchone()
    c.close()
    if not r: return None
    ev = json.loads(r[2]); shots = ev.get('screenshots') or []
    if not shots: return None
    fp = os.path.join(SHOT_DIR, shots[0]['file'])
    if not os.path.exists(fp): return None
    return {'device': r[0], 'order': r[1], 'path': fp, 'name': shots[0]['file']}

def ai_read(data_url, rule_text):
    sysprompt = ('你是客服聊天截图识别助手。从截图中提取客服发送的消息原文,并说明为什么这是误提交。'
                 '只回答JSON:{"customer_msg":"客服消息原文","order_no":"截图中的订单号或空字符串","reason":"为什么这是误提交"}。'
                 '判定规则:' + rule_text)
    body = json.dumps({'model': 'deepseek-v4-flash', 'messages': [
        {'role': 'system', 'content': sysprompt},
        {'role': 'user', 'content': [
            {'type': 'text', 'text': '识别这张误提交截图,提取信息。'},
            {'type': 'image_url', 'image_url': {'url': data_url}}
        ]}
    ], 'stream': True}).encode()
    req = urllib.request.Request(EP + '/.cloud/llm/chat/completions', data=body, headers=HDR)
    r = urllib.request.urlopen(req, timeout=40)
    content = ''
    for line in r:
        line = line.decode('utf-8', 'replace').strip()
        if line.startswith('data: ') and '[DONE]' not in line:
            try:
                d = json.loads(line[6:])
                ch = d.get('choices', [{}])[0].get('delta', {}).get('content')
                if ch: content += ch
            except Exception: pass
    content = content.replace('```json', '').replace('```', '').strip()
    return json.loads(content)

def load_rule():
    req = urllib.request.Request(EP + '/.cloud/database/rest/judge_rules?select=rule_text&rule_key=eq.guidance_default&limit=1', headers=HDR)
    r = urllib.request.urlopen(req, timeout=10)
    rows = json.loads(r.read().decode())
    return rows[0]['rule_text'] if rows else ''

def push_case(result, img_data_url, device, order):
    payload = {
        'device_no': device,
        'order_no': result.get('order_no') or order or None,
        'customer_msg': result.get('customer_msg') or '(未识别到消息)',
        'verdict': 'guided_false',
        'reason': result.get('reason') or '误提交案例',
        'source': 'ledger',
        'image_url': img_data_url
    }
    body = json.dumps(payload).encode()
    req = urllib.request.Request(EP + '/.cloud/database/rest/guidance_cases', data=body, headers=HDR)
    r = urllib.request.urlopen(req, timeout=15)
    return r.status

def main():
    if len(sys.argv) < 2:
        print('用法: python add_case_from_ledger.py <设备号> [订单号]'); return 1
    device = sys.argv[1]
    order = sys.argv[2] if len(sys.argv) > 2 else None
    shot = get_ledger_shot(device, order)
    if not shot:
        print(f'未找到设备 {device} 的截图'); return 1
    print(f'取到截图: {shot["name"]} (订单 {shot["order"]})')
    raw = open(shot['path'], 'rb').read()
    data_url = 'data:image/png;base64,' + base64.b64encode(raw).decode()
    rule = load_rule()
    print('AI 读图中...')
    result = ai_read(data_url, rule)
    print('识别结果:', json.dumps(result, ensure_ascii=False)[:300])
    status = push_case(result, data_url, shot['device'], shot['order'])
    print(f'已写入云端案例库 HTTP {status}，分机下次判定生效')
    return 0

if __name__ == '__main__':
    sys.exit(main())
