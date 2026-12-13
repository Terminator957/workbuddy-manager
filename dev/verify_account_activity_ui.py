"""Headless v2.12.5 account-note/activity regression with isolated mocked APIs."""
import functools
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import expect, sync_playwright

root = Path(__file__).resolve().parents[1]
shots = Path(os.environ.get('WB_SHOTS', str(Path(tempfile.gettempdir())/'wb-account-activity')))
shots.mkdir(parents=True, exist_ok=True)
now = int(time.time())
common = dict(realm='cn', expires_at=now+86400*30, remain_seconds=86400*30,
              is_expired=False, in_pool=True, disabled=False, healthy=True,
              success_count=2, credits=100, last_success=datetime.fromtimestamp(now-9*86400, timezone.utc).isoformat())
accounts = [dict(common,uid='12345678-test',nickname='主力账号',note='工作用账号',file='workbuddy-a.json'),
            dict(common,uid='87654321-test',nickname='备用账号',note='',success_count=0,file='workbuddy-b.json')]
seen = []
class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args): pass
server = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(root/'web/out')))
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get('WB_CHROMIUM'), headless=True)
        ctx = browser.new_context(viewport={'width':1440,'height':1000}, locale='zh-CN', timezone_id='Asia/Shanghai')
        ctx.add_init_script("localStorage.setItem('workbuddy-manager:locale','zh-CN');localStorage.setItem('theme','dark');localStorage.setItem('workbuddy-manager:dock-tip-dismissed','true')")
        def api(route):
            u=urlparse(route.request.url); path=u.path; q=parse_qs(u.query); seen.append((path,q)); data={}
            rows=[dict(account=a['nickname']+'('+a['uid'][:8]+')',nickname=a['nickname'],uid8=a['uid'][:8],note=a['note'],requests=2,tokens=200,credit=1,cost=None,day='2026-12-13',model='deepseek-v4.1-flash') for a in accounts]
            if path == '/api/me': data=dict(username='fixture',role='admin')
            elif path == '/api/upstreams': data=dict(items=[dict(id=1,name='默认分组',auth_dir='/auths',enabled=True,is_default=True)])
            elif path == '/api/accounts': data=dict(total=2,accounts=accounts,manageable=True)
            elif path == '/api/upstream/status': data=dict(connected=True,accounts=accounts,total=2,healthy=2,disabled=0)
            elif path == '/api/accounts/admin-api-status': data=dict(enabled=True)
            elif path == '/api/accounts/refresh-credits': data=dict(total=2,succeeded=2,failed=[],credits={a['uid']:100 for a in accounts},meta={})
            elif path == '/api/account-risk': data=dict(items=[],total=0,failed_groups=[])
            elif path in ('/api/keys','/api/stats/daily','/api/stats/hourly','/api/stats/by-model','/api/stats/by-key'): data=[]
            elif path == '/api/stats/credits': data=dict(today={},week={},total=dict(income=0,expense=0,net=0),daily=[])
            elif path in ('/api/stats/by-account','/api/stats/by-account-model'): data=dict(items=rows)
            elif path == '/api/stats/upstream': data=dict(available=False)
            elif path == '/api/logs': data=dict(items=[dict(id=i+1,ts=now,status=200,model='cn:deepseek-v4.1-flash',key_name='fixture',ip='192.0.2.1',account=r['account'],latency_ms=500,prompt_tokens=100,completion_tokens=10,stream=False) for i,r in enumerate(rows) if not q.get('account') or q['account']==[r['uid8']]],total=1 if q.get('account') else 2,page=1,size=50)
            route.fulfill(status=200,content_type='application/json',body=json.dumps(data))
        ctx.route('**/api/**', api)
        page=ctx.new_page();errors=[]
        page.on('pageerror', lambda e: errors.append(str(e)))
        base=f'http://127.0.0.1:{server.server_port}'
        for path in ('accounts','dashboard','stats','logs'):
            page.goto(base+'/'+path+'/',wait_until='networkidle')
            expect(page.get_by_text('工作用账号',exact=False).filter(visible=True).first).to_be_visible()
            if path == 'accounts':
                row=page.locator('tbody tr').filter(has_text='主力账号')
                expect(row).to_contain_text('长期未活动')
                expect(row).to_contain_text('在线')
                expect(page.locator('tbody tr').filter(has_text='备用账号')).not_to_contain_text('长期未活动')
            else:
                expect(page.get_by_text('无备注',exact=False).filter(visible=True).first).to_be_visible()
            if path == 'stats':
                expect(page.locator('tbody tr').filter(has_text='工作用账号')).to_have_count(2)
            if path == 'logs':
                page.get_by_role('combobox',name='账号',exact=True).click()
                page.get_by_role('option',name='主力账号 (工作用账号)',exact=True).click()
                page.wait_for_load_state('networkidle')
                assert any(p=='/api/logs' and q.get('account')==['12345678'] for p,q in seen)
                expect(page.locator('tbody tr')).to_have_count(1)
            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                page.wait_for_timeout(300)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), path
                if path == 'logs':
                    trigger=page.get_by_role('combobox',name='账号',exact=True)
                    assert trigger.evaluate('(e) => e.getBoundingClientRect().right <= e.parentElement.getBoundingClientRect().right + 1'), 'account filter must not overlap adjacent controls'
                page.screenshot(path=str(shots/f'{path}-{width}.png'),full_page=True)
            page.set_viewport_size({'width':1440,'height':1000})
        assert not errors,errors
        assert 'NaN' not in page.inner_text('body')
        browser.close()
    print('PASS: notes and explicit empty notes across dashboard/stats/logs, account log filter, long-idle remains online, zero-success excluded, desktop/mobile rendering; mocked APIs')
finally:
    server.shutdown();server.server_close()
