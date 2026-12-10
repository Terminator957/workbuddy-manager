"""Exercise the exported backup page against isolated fixtures, never a real DB.

Serve web/out on 127.0.0.1:7960. WB_BASE, WB_CHROMIUM and WB_SHOTS override
the local server, headless Chrome executable and screenshot directory.
"""
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

base = os.environ.get('WB_BASE', 'http://127.0.0.1:7960')
shots = Path(os.environ.get('WB_SHOTS', str(Path(tempfile.gettempdir()) / 'wb-db-ui')))
shots.mkdir(parents=True, exist_ok=True)
state = {'compacts': 0}
tables = dict(request_logs=1234, tap_turns=0, checkin_logs=567,
              account_risk_events=12, task_logs=89)
pg_status = dict(running=False, logs=[], ok=None)
pg_config = dict(enabled=False, host='', port=5432, dbname='', user='', password='',
                 sslmode='prefer', interval_minutes=0, keep_local_backup=True,
                 last_export_at=0, last_import_at=0)

with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.environ.get('WB_CHROMIUM'), headless=True)
    context = browser.new_context(viewport={'width': 1440, 'height': 1000}, locale='zh-CN')
    context.add_init_script("localStorage.setItem('workbuddy-manager:locale','zh-CN');"
                            "localStorage.setItem('workbuddy-manager:dock-tip-dismissed','true')")
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def api(route):
        path = urlparse(route.request.url).path
        data = {}
        if path == '/api/me':
            data = dict(username='fixture', role='admin')
        elif path == '/api/upstreams':
            data = dict(items=[dict(id=1, name='测试分组', enabled=True, is_default=True)])
        elif path == '/api/users':
            data = []
        elif path == '/api/settings/upstream':
            data = dict(available=False, schedule={}, pool={}, cooldown={}, features={},
                        session_sticky={}, prompt={}, server={}, upstream={}, admin={},
                        **{'global': {}})
        elif path == '/api/settings/pg-sync':
            data = dict(config=pg_config, status=pg_status)
        elif path == '/api/settings/pg-sync/status':
            data = pg_status
        elif path == '/api/maintenance/database':
            data = dict(db_bytes=(32 if state['compacts'] else 64) * 1024**2,
                        wal_bytes=4096, shm_bytes=32768, tables=tables, last=None)
        elif path == '/api/maintenance/database/compact':
            assert route.request.method == 'POST'
            state['compacts'] += 1
            data = dict(before_bytes=64 * 1024**2, after_bytes=32 * 1024**2,
                        saved_bytes=32 * 1024**2)
        elif route.request.method != 'GET':
            raise AssertionError(f'Unexpected write: {path}')
        route.fulfill(status=200, content_type='application/json', body=json.dumps(data))

    context.route('**/api/**', api)
    page.goto(base + '/settings/backup/', wait_until='networkidle')
    assert not errors, errors
    expect(page.get_by_text('数据库维护', exact=True)).to_be_visible()
    expect(page.get_by_text('64.00 MB', exact=True)).to_be_visible()
    expect(page.get_by_text('从未执行', exact=True)).to_be_visible()
    compact = page.get_by_role('button', name='压缩数据库', exact=True)
    for width in (1440, 390):
        page.set_viewport_size({'width': width, 'height': 1000})
        compact.scroll_into_view_if_needed()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(shots / f'database-{width}.png'))
    compact.click()
    dialog = page.get_by_role('alertdialog')
    expect(dialog).to_be_visible()
    assert '暂停数据库写入' in dialog.inner_text()
    assert state['compacts'] == 0
    dialog.get_by_role('button', name='取消', exact=True).click()
    expect(dialog).not_to_be_visible()
    assert state['compacts'] == 0
    compact.click()
    dialog.get_by_role('button', name='压缩数据库', exact=True).click()
    expect(page.get_by_text('32.00 MB', exact=True)).to_be_visible()
    assert state['compacts'] == 1
    assert '释放 32.00 MB' in page.locator('body').inner_text()
    assert tables == dict(request_logs=1234, tap_turns=0, checkin_logs=567,
                          account_risk_events=12, task_logs=89)
    assert not errors, errors
    browser.close()
print('PASS: database status, desktop/mobile layout, cancel without write, '
      'one confirmed mocked compact, result feedback, no browser errors')
