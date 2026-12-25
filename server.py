"""币安官方登录二维码 -> 扫码上号助手 (Render 常开服务)
仅展示币安官方登录页生成的二维码给朋友扫; 登录态落在本服务的浏览器上下文,
读到的 p20t/csrftoken 直接 POST 到主 Worker /auto/add 入库。不记录凭证日志。
"""
import base64, json, os, re, threading, time, uuid, urllib.parse, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = os.environ.get('ONBOARD_KEY', 'pm-onboard-2026-8821').strip()
WORKER = os.environ.get('WORKER_URL', 'https://signal.sjhy.club').rstrip('/')
AMT_BTC = os.environ.get('AMT_BTC', '50')
AMT_ETH = os.environ.get('AMT_ETH', '25')
COIN_SCOPE = os.environ.get('COIN_SCOPE', 'BOTH')
LOGIN_URL = 'https://www.binance.com/zh-CN/login'
TTL = 300  # 5 分钟

SESS = {}
LOCK = threading.Lock()
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')

def now(): return int(time.time())

def gc():
    t = now()
    with LOCK:
        for k in [k for k, v in SESS.items() if t - v['created'] > TTL]:
            SESS.pop(k, None)

def post_add(token, cred, amt_btc, amt_eth, coin_scope):
    body = json.dumps({'token': token, 'cred': cred,
                       'amtBtc': amt_btc, 'amtEth': amt_eth,
                       'coinScope': coin_scope}).encode('utf-8')
    req = urllib.request.Request(WORKER + '/auto/add', data=body, method='POST', headers={
        'content-type': 'application/json', 'user-agent': 'onboard-relay/1.0'})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))

QR_FIND_SELS = ['[class*="qrcode" i] canvas', '[class*="qr-code" i] canvas',
                '[data-testid*="qr" i] canvas', '[class*="qrcode" i] img',
                'canvas', 'img[src*="qr" i]', '[class*="qrcode" i]',
                '[class*="qr-code" i]', '[data-testid*="qr" i]', 'img[alt*="qr" i]']

def is_qr_like(raw):
    """校验截图是否真二维码：近正方形 + 黑白比例 + 三个 1:1:3:1:1 定位图案。"""
    try:
        import cv2, numpy as np
        im = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
        if im is None: return False, 'noimg'
        h, w = im.shape[:2]
        if h < 80 or w < 80 or abs(h - w) > max(12, 0.15 * max(h, w)):
            return False, 'size %dx%d' % (w, h)
        b = (cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) < 128).astype(np.uint8)
        ratio = float(b.mean())
        if not (0.28 <= ratio <= 0.72): return False, 'ratio %.2f' % ratio
        N = min(h, w)
        unit = max(2, N // 29)
        L = 7 * unit
        def pat(line):
            bl = [float(line[i*unit:(i+1)*unit].mean()) for i in range(7)]
            return all(bl[i] > 0.60 for i in (0, 2, 3, 4, 6)) and all(bl[i] < 0.40 for i in (1, 5))
        def finder_at(y, x):
            if y + L > h or x + L > w: return False
            return pat(b[y + 3*unit, x:x+L]) and pat(b[y:y+L, x + 3*unit])
        zones = [('TL', (0, max(0, min(N//3, h-L))), (0, max(0, min(N//3, w-L)))),
                 ('TR', (0, max(0, min(N//3, h-L))), (max(0, w-N//3), max(0, w-L))),
                 ('BL', (max(0, h-N//3), max(0, h-L)), (0, max(0, min(N//3, w-L))))]
        hits = []
        for name, yr, xr in zones:
            ok = False
            for y in range(yr[0], yr[1] + 1):
                for x in range(xr[0], xr[1] + 1):
                    if finder_at(y, x): ok = True; break
                if ok: break
            if ok: hits.append(name)
        return len(hits) >= 3, 'finders=%s ratio=%.2f size=%dx%d' % (hits, ratio, w, h)
    except Exception as e:
        return False, 'err ' + str(e)[:80]
QR_SWITCH_SELS = [
    'text=扫码登录', 'text=二维码登录', 'text=使用二维码登录', 'text=Scan to Log In',
    'text=QR Code', 'text=扫码', '[aria-label*="QR" i]', '[aria-label*="扫码" i]',
    '[aria-label*="二维码" i]', '[title*="QR" i]', '[title*="扫码" i]',
    '[data-testid*="qr" i]', '[class*="qr-tab" i]', '[class*="qrcode-tab" i]',
]

def qr_candidates(page):
    """列出所有可能承载二维码的 canvas/img，用于定位真正的二维码元素。"""
    out, err = [], ''
    js = """els => els.map((e,i) => {
      const r = e.getBoundingClientRect();
      const cs = getComputedStyle(e);
      return {i, tag:e.tagName, cls:String(e.className||'').slice(0,120),
        id:e.id||'', alt:e.alt||'', src:String(e.src||'').slice(0,120),
        w:Math.round(r.width), h:Math.round(r.height),
        pcls:String((e.parentElement&&e.parentElement.className)||'').slice(0,120),
        pid:(e.parentElement&&e.parentElement.id)||'',
        vis: !!(r.width && r.height && cs.visibility !== 'hidden' && cs.display !== 'none')};
    })"""
    try:
        items = page.eval_on_selector_all('canvas, img', js)
    except Exception as e:
        return [{'err': str(e)[:200]}]
    for it in items:
        if not it.get('vis') or it.get('w', 0) < 40 or it.get('h', 0) < 40:
            continue
        sel = 'canvas' if it['tag'] == 'CANVAS' else 'img'
        try:
            el = page.locator(sel).nth(it['i'])
            if el.count() and el.is_visible():
                it['shot'] = base64.b64encode(el.screenshot(timeout=3000)).decode('ascii')
        except Exception as e:
            it['shotErr'] = str(e)[:100]
        out.append(it)
    return out[:12]

def find_qr(page):
    """只返回通过结构校验的真二维码，绝不把别的 canvas 或整页截图当二维码。"""
    tried = []
    for sel in QR_FIND_SELS:
        try:
            loc = page.locator(sel)
            cnt = min(loc.count(), 8)
            for i in range(cnt):
                el = loc.nth(i)
                try:
                    if not el.is_visible(): continue
                    box = el.bounding_box()
                    if not box or box['width'] < 80 or box['height'] < 80: continue
                    raw = el.screenshot(timeout=4000)
                    ok, why = is_qr_like(raw)
                    tried.append({'sel': sel, 'i': i, 'ok': ok, 'why': why})
                    if ok:
                        return base64.b64encode(raw).decode('ascii'), '%s#%d' % (sel, i)
                except Exception:
                    continue
        except Exception:
            continue
    return '', ''

def page_diag(page):
    try:
        buttons = page.eval_on_selector_all(
            'button, a[role="button"], [role="tab"]',
            'els => els.slice(0,60).map(e=>({t:(e.innerText||"").trim().slice(0,40),'
            'a:e.getAttribute("aria-label")||"",ti:e.getAttribute("title")||""}))'
            '.filter(x=>x.t||x.a||x.ti)')
    except Exception:
        buttons = []
    try:
        imgs = page.eval_on_selector_all(
            'img', 'els => els.slice(0,20).map(e=>({alt:e.alt||"",src:(e.src||"").slice(0,110)}))')
    except Exception:
        imgs = []
    try:
        frames = page.eval_on_selector_all('iframe', 'els => els.map(e=>(e.src||"").slice(0,140))')
    except Exception:
        frames = []
    try:
        qr_hits = page.eval_on_selector_all(
            '*',
            'els => els.filter(e=>{const s=((e.className||"").toString()+" "+(e.id||"")+" "'
            '+(e.getAttribute("aria-label")||"")+" "+(e.getAttribute("title")||"")'
            '+" "+(e.getAttribute("data-testid")||"")).toLowerCase();'
            'return /qr|scan|二维码|扫码/.test(s);}).slice(0,25).map(e=>({tag:e.tagName,'
            'cls:(e.className||"").toString().slice(0,80),id:e.id||"",'
            'aria:e.getAttribute("aria-label")||"",t:(e.innerText||"").trim().slice(0,40)}))')
    except Exception:
        qr_hits = []
    return {'buttons': buttons[:40], 'imgs': imgs[:15],
            'frames': frames[:10], 'qrHits': qr_hits}

def dismiss_cookie(page):
    """关掉 OneTrust Cookie 同意弹窗，避免遮挡登录区。"""
    for sel in ['button:has-text("全部拒绝")', 'button:has-text("接受所有 Cookie")',
                'button:has-text("全部允许")', 'button[aria-label*="Reject All" i]']:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 5)):
                el = loc.nth(i)
                if el.is_visible():
                    el.click(timeout=2000, force=True)
                    page.wait_for_timeout(800)
                    return sel
        except Exception:
            continue
    # 兜底：直接隐藏 OneTrust 弹窗容器
    try:
        page.evaluate("() => { const e=document.getElementById('onetrust-consent-sdk'); if(e) e.style.display='none'; }")
        return 'hide_onetrust'
    except Exception:
        return ''

def ensure_qr(page):
    """币安登录页默认邮箱/手机号登录，关 Cookie 弹窗后点「二维码登录」图标。"""
    dismissed = dismiss_cookie(page)
    qr_b64, qr_sel = find_qr(page)
    switched = ''
    if not qr_b64:
        # 实测 v1.5 诊断: 入口为 aria-label='二维码登录' 的 DIV, 位于 .qr-login-entry 内
        for sel in ['[aria-label="二维码登录"]', '.qr-login-entry [aria-label*="二维码"]',
                    '.qr-login-entry', '.qrcode-login-popup'] + QR_SWITCH_SELS:
            try:
                loc = page.locator(sel)
                for i in range(min(loc.count(), 3)):
                    el = loc.nth(i)
                    if el.is_visible():
                        el.click(timeout=2000, force=True)
                        switched = sel
                        page.wait_for_timeout(2500)
                        qr_b64, qr_sel = find_qr(page)
                        if qr_b64:
                            break
                if qr_b64: break
            except Exception:
                continue
    d = page_diag(page)
    d['dismissedCookie'] = dismissed
    return qr_b64, qr_sel, switched, d

def run_session(sid, token, amt_btc, amt_eth, coin_scope):
    s = SESS.get(sid)
    if not s: return
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=[
                '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
                '--disable-blink-features=AutomationControlled'])
            ctx = browser.new_context(user_agent=UA, locale='zh-CN',
                                      viewport={'width': 1280, 'height': 900})
            page = ctx.new_page()
            netlog = []
            def _on_resp(r):
                try:
                    u = r.url
                    low = u.lower()
                    if any(k in low for k in ('qr', 'login', 'auth', 'bapi/accounts', 'sapi')):
                        it = {'u': u[:170], 's': r.status}
                        if 'qr' in low or 'login' in low:
                            try: it['b'] = (r.text() or '')[:220]
                            except Exception: pass
                        netlog.append(it)
                        if len(netlog) > 40: del netlog[:-40]
                except Exception:
                    pass
            page.on('response', _on_resp)
            try:
                resp = page.goto(LOGIN_URL, wait_until='domcontentloaded', timeout=30000)
                http_status = resp.status if resp else 0
            except Exception as e:
                s.update(status='error', error='打开币安登录页失败：' + str(e)[:120],
                         diag={'step': 'goto'})
                browser.close(); return
            # 等二维码/登录表单渲染
            page.wait_for_timeout(4000)
            title = page.title()
            url = page.url
            body_txt = (page.inner_text('body') or '')[:400]
            blocked = http_status in (403, 451) or any(
                w in body_txt.lower() for w in ('restricted', 'too many requests', '验证中心', '滑块'))
            # 自动切到「扫码登录」并取官方二维码
            qr_b64, qr_sel, switched, dom = ensure_qr(page)
            s.update(status='waiting' if not blocked else 'blocked',
                     qr=qr_b64, qrSel=qr_sel, qrAt=now(),
                     diag={'http': http_status, 'title': title[:120], 'url': url[:160],
                           'blocked': blocked, 'switched': switched,
                           'qrSel': qr_sel, 'dom': dom})
            if blocked:
                browser.close(); return
            if not qr_b64:
                s.update(status='error', error='未识别到币安官方二维码，请点「刷新 / 重新生成二维码」重试')
                browser.close(); return
            # 轮询等待朋友扫码登录成功（币安二维码会定时刷新，同步更新给前端）
            deadline = now() + TTL - 8
            loop_i = 0
            while now() < deadline and SESS.get(sid):
                page.wait_for_timeout(2000)
                loop_i += 1
                if loop_i % 6 == 0:
                    try:
                        nq, _ = find_qr(page)
                        # 连续两次不同才更新，避免 canvas 重绘抖动把已截图给朋友的二维码换掉
                        if nq and nq != s.get('qr'):
                            if s.get('candQr') == nq and now() - s.get('qrAt', 0) >= 20:
                                s['qr'] = nq; s['qrAt'] = now(); s['candQr'] = ''
                            else:
                                s['candQr'] = nq
                        else:
                            s['candQr'] = ''
                    except Exception:
                        pass
                try:
                    cookies = ctx.cookies()
                except Exception:
                    continue
                m = {c['name']: c['value'] for c in cookies
                     if c['name'] in ('p20t', 'csrftoken', 'cr00', 'csrf')}
                p20t = m.get('p20t') or ''
                csrf = m.get('csrftoken') or m.get('cr00') or m.get('csrf') or ''
                csrf_name = 'csrftoken' if m.get('csrftoken') else ('cr00' if m.get('cr00') else 'csrf')
                if loop_i % 3 == 1:
                    try:
                        wd = {'url': page.url[:120], 'title': (page.title() or '')[:80],
                              'cookies': sorted(set(c['name'] for c in cookies))[:25],
                              'p20t': bool(p20t), 'csrf': bool(csrf),
                              'body': (page.inner_text('body') or '').replace('\n', ' ')[:160],
                              'net': list(netlog[-18:])}
                        s['diag'] = dict(s.get('diag') or {}, wait=wd)
                    except Exception:
                        pass
                if re.match(r'^web\.[A-Za-z0-9._-]{8,}$', p20t) and len(csrf) >= 8:
                    cred = 'p20t=' + p20t + '; ' + csrf_name + '=' + csrf
                    # 凭证绝不写日志，只在内存中传给 /auto/add
                    try:
                        res = post_add(token, cred, amt_btc, amt_eth, coin_scope)
                        s.update(status='done' if res.get('ok') else 'error',
                                 resultMsg=str(res.get('msg') or res.get('error') or '')[:300])
                    except urllib.error.HTTPError as e:
                        s.update(status='error',
                                 resultMsg='账号库写入失败 HTTP ' + str(e.code))
                    except Exception:
                        s.update(status='error', resultMsg='账号库写入失败（网络/登录态失效）')
                    browser.close(); return
            s.setdefault('status', 'waiting')
            if s['status'] == 'waiting':
                s.update(status='timeout', error='5 分钟内未检测到扫码登录，请重新开始')
            browser.close()
    except Exception as e:
        s.update(status='error', error='运行异常：' + str(e)[:160])
    finally:
        # 清掉内存中的会话 token 与页面引用
        if sid in SESS:
            SESS[sid]['token'] = ''

PAGE = '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>币安扫码上号助手</title><style>
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#0e1116;color:#e8eaed;
max-width:520px;margin:0 auto;padding:20px 16px 40px;line-height:1.6}
h1{font-size:20px;color:#f0b90b;margin:0 0 6px}.sub{color:#9aa0a6;font-size:13px;margin-bottom:18px}
label{display:block;font-size:13px;color:#c8cdd2;margin:12px 0 4px}
input{width:100%;box-sizing:border-box;background:#181d24;border:1px solid #2b3340;color:#fff;
border-radius:8px;padding:10px 12px;font-size:14px}
button{width:100%;background:#f0b90b;color:#111;border:0;border-radius:8px;padding:12px;
font-size:15px;font-weight:700;margin-top:16px;cursor:pointer}
button:disabled{opacity:.5;cursor:default}.card{background:#181d24;border:1px solid #2b3340;
border-radius:10px;padding:14px;margin-top:16px}
#qr img{width:100%;max-width:300px;display:block;margin:0 auto;border-radius:8px;background:#fff}
.msg{font-size:13px;margin-top:10px}.ok{color:#4ade80}.err{color:#f87171}.warn{color:#fbbf24}
code{background:#242b35;padding:1px 5px;border-radius:4px;font-size:12px}
</style></head><body>
<h1>扫码上号助手</h1>
<div class="sub">展示币安官方登录二维码给朋友扫 → 扫码成功后自动写入账号库。不抓包、不输密码、不装软件。</div>
<label>助手密钥（已预填，不用改）</label><input id="key" type="password" value="pm-onboard-2026-8821">
<label>主 App 登录凭据（pm_token_v1）</label><input id="token" type="password" placeholder="用于把账号写入你自己的账号库">
<label>BTC 单笔额度（5~250 U）</label><input id="ab" value="50">
<label>ETH 单笔额度（5~125 U）</label><input id="ae" value="25">
<label>币种范围</label><input id="scope" value="BOTH" placeholder="BOTH / BTCUSDT / ETHUSDT">
<button id="go">① 生成币安官方登录二维码</button>
<div class="card" id="out" style="display:none">
  <div id="qr"></div><div class="msg" id="msg"></div><pre id="diag" style="font-size:11px;color:#7f8792;white-space:pre-wrap"></pre>
</div>
<script>
let sid='',timer=null,lastQr='';
const $=id=>document.getElementById(id);
$('ab').value=QUOTE_BTC; $('ae').value=QUOTE_ETH; $('scope').value=QUOTE_SCOPE;
function poll(){
  if(!sid) return;
  fetch('/status?id='+encodeURIComponent(sid)+'&key='+encodeURIComponent($('key').value))
   .then(r=>r.json()).then(d=>{
    if(d.qr && d.qr!==lastQr){lastQr=d.qr;$('qr').innerHTML='<img src="data:image/png;base64,'+d.qr+'">';}
    if(d.diag) $('diag').textContent='诊断: '+JSON.stringify(d.diag);
    const m=$('msg');
    if(d.status==='waiting'){m.className='msg warn';m.textContent='② 请朋友用币安 App「扫一扫」确认登录，成功后自动入库…';timer=setTimeout(poll,2000);}
    else if(d.status==='done'){m.className='msg ok';m.textContent='✅ 已写入账号库：'+(d.resultMsg||'');$('go').disabled=false;}
    else if(d.status==='blocked'){m.className='msg err';m.textContent='⚠️ 币安拦住了本服务器出口（风控/滑块），请改用本机助手';$('go').disabled=false;}
    else if(d.status==='timeout'||d.status==='error'){m.className='msg err';m.textContent='❌ '+(d.error||d.resultMsg||'失败');$('go').disabled=false;}
    else timer=setTimeout(poll,2000);
   }).catch(()=>{timer=setTimeout(poll,3000);});
}
$('go').onclick=()=>{
  if(timer) clearTimeout(timer); $('qr').innerHTML=''; lastQr=''; $('diag').textContent='';
  $('go').disabled=true; $('out').style.display='block';
  $('msg').className='msg warn'; $('msg').textContent='正在打开币安官方登录页…';
  fetch('/start',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({
    key:$('key').value,token:$('token').value,amtBtc:$('ab').value,amtEth:$('ae').value,coinScope:$('scope').value
  })}).then(r=>r.json()).then(d=>{
    if(!d.ok){$('msg').className='msg err';$('msg').textContent=d.error||'启动失败';$('go').disabled=false;return;}
    sid=d.id; poll();
  }).catch(()=>{$('msg').className='msg err';$('msg').textContent='网络错误';$('go').disabled=false;});
};
</script></body></html>'''.replace('QUOTE_BTC', json.dumps(AMT_BTC)).replace('QUOTE_ETH', json.dumps(AMT_ETH)).replace('QUOTE_SCOPE', json.dumps(COIN_SCOPE))

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass  # 绝不记录可能含凭证的请求信息
    def send(self, code, obj, ctype='application/json; charset=utf-8'):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8') if isinstance(obj, (dict, list)) else obj
        self.send_response(code)
        self.send_header('content-type', ctype)
        self.send_header('cache-control', 'no-store')
        self.send_header('access-control-allow-origin', '*')
        self.send_header('access-control-allow-methods', 'GET,POST,OPTIONS')
        self.send_header('access-control-allow-headers', 'content-type')
        self.send_header('content-length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('access-control-allow-origin', '*')
        self.send_header('access-control-allow-methods', 'GET,POST,OPTIONS')
        self.send_header('access-control-allow-headers', 'content-type')
        self.send_header('content-length', '0')
        self.end_headers()
    def auth(self, key):
        return bool(KEY) and bool(key) and key == KEY
    def do_GET(self):
        gc()
        p = self.path.split('?')[0]
        if p == '/ping':
            return self.send(200, {'ok': True, 'service': 'event-contract-onboard', 'keyReady': bool(KEY)})
        if p == '/cancel':
            q = {}
            for part in self.path.split('?', 1)[1].split('&') if '?' in self.path else []:
                if '=' in part:
                    a, b = part.split('=', 1)
                    q[a] = urllib.parse.unquote(b)
            if not self.auth(q.get('key', '')): return self.send(401, {'ok': False, 'error': 'bad_key'})
            with LOCK:
                n = len(SESS)
                SESS.clear()
            return self.send(200, {'ok': True, 'cleared': n})
        if p == '/':
            return self.send(200, PAGE.encode('utf-8'), 'text/html; charset=utf-8')
        if p == '/status':
            q = {}
            for part in self.path.split('?', 1)[1].split('&') if '?' in self.path else []:
                if '=' in part:
                    a, b = part.split('=', 1)
                    q[a] = urllib.parse.unquote(b)
            if not self.auth(q.get('key', '')): return self.send(401, {'ok': False, 'error': 'bad_key'})
            s = SESS.get(q.get('id', ''))
            if not s: return self.send(404, {'ok': False, 'error': 'no_session'})
            return self.send(200, {k: s.get(k) for k in ('status', 'qr', 'diag', 'error', 'resultMsg')})
        return self.send(404, {'ok': False, 'error': 'not_found'})
    def do_POST(self):
        gc()
        p = self.path.split('?')[0]
        if p == '/probe':
            # 一次性探针：只打开币安登录页并报告状态，不读凭证、不入库
            try:
                n = int(self.headers.get('content-length') or '0')
                body = json.loads(self.rfile.read(n).decode('utf-8')) if n else {}
                if not self.auth(body.get('key', '')): return self.send(401, {'ok': False, 'error': 'bad_key'})
                from playwright.sync_api import sync_playwright
                with sync_playwright() as pw:
                    br = pw.chromium.launch(headless=True, args=['--no-sandbox', '--disable-dev-shm-usage'])
                    pg = br.new_page(user_agent=UA, locale='zh-CN')
                    try:
                        r = pg.goto(LOGIN_URL, wait_until='domcontentloaded', timeout=25000)
                        st = r.status if r else 0
                    except Exception as e:
                        return self.send(200, {'ok': False, 'error': str(e)[:150]})
                    pg.wait_for_timeout(3500)
                    txt = (pg.inner_text('body') or '')[:300]
                    title = pg.title()[:100]
                    qr_b64, qr_sel, switched, dom = ensure_qr(pg)
                    br.close()
                    return self.send(200, {'ok': True, 'http': st, 'title': title,
                                           'qrFound': bool(qr_b64), 'qrSel': qr_sel,
                                           'switched': switched, 'body': txt,
                                           'dom': dom, 'qr': qr_b64[:300000],
                                           'cands': qr_candidates(pg)})
            except Exception as e:
                return self.send(200, {'ok': False, 'error': str(e)[:150]})
        if p == '/start':
            try:
                n = int(self.headers.get('content-length') or '0')
                b = json.loads(self.rfile.read(n).decode('utf-8'))
            except Exception:
                return self.send(400, {'ok': False, 'error': 'bad_body'})
            if not self.auth(b.get('key', '')): return self.send(401, {'ok': False, 'error': 'bad_key'})
            tk = str(b.get('token') or '').strip()
            if len(tk) < 16: return self.send(400, {'ok': False, 'error': '请先填写主 App 登录凭据（pm_token_v1）'})
            if len([v for v in SESS.values() if v.get('status') in ('starting', 'waiting')]) >= 1:
                return self.send(429, {'ok': False, 'error': '已有上号会话进行中，请稍候'})
            sid = uuid.uuid4().hex[:12]
            SESS[sid] = {'created': now(), 'status': 'starting', 'token': tk}
            threading.Thread(target=run_session,
                             args=(sid, tk, str(b.get('amtBtc') or AMT_BTC),
                                   str(b.get('amtEth') or AMT_ETH), str(b.get('coinScope') or COIN_SCOPE)),
                             daemon=True).start()
            return self.send(200, {'ok': True, 'id': sid})
        return self.send(404, {'ok': False, 'error': 'not_found'})

import urllib.parse
if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8788'))
    ThreadingHTTPServer(('0.0.0.0', port), H).serve_forever()
