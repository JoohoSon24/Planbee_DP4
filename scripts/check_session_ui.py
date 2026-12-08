"""Pre-session check for DPM5 user sessions, in a real browser: tutorial, skip notices, [blank] picker, session log.

    python3 scripts/check_session_ui.py --url http://127.0.0.1:8000            # local server started with --llm live
    PLANBEE_PASSWORD=... python3 scripts/check_session_ui.py --url https://<session address> --user planbee
    add --headed to watch

The tutorial sends one real report (Ben · B2), so the server must run the live model.
It runs as participant "check" (its own folder under runs/sessions/), then ends that session and resets the board.
Results go to eval/session_check/<timestamp>/ (report.md, screenshots, the downloaded log).
"""
from pathlib import Path
from datetime import datetime
import argparse
import json
import os
import re
import sys
import time

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sys.exit('Playwright is missing: pip install playwright && python3 -m playwright install chromium')

ROOT = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser()
p.add_argument('--url', default='http://127.0.0.1:8000')
p.add_argument('--user', default=os.environ.get('PLANBEE_USER', 'planbee'))
p.add_argument('--password', default=os.environ.get('PLANBEE_PASSWORD', ''))
p.add_argument('--headed', action='store_true')
p.add_argument('--timeout', type=int, default=240, help='seconds to wait for the plans of one report')
a = p.parse_args()
URL = a.url.rstrip('/')
out = ROOT / 'eval' / 'session_check' / datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
out.mkdir(parents=True, exist_ok=True)
results, errors = [], []


def step(name):
    def wrap(fn):
        started = time.monotonic()
        try:
            detail, ok = fn() or '', True
        except Exception as exc:
            ok, detail = False, f'{type(exc).__name__}: {exc}'.splitlines()[0][:300]
        shot = out / f'{len(results) + 1:02d}_{re.sub(r"[^a-z0-9]+", "_", name.lower())[:40]}.png'
        try:
            page.screenshot(path=str(shot))
        except Exception:
            shot = None
        results.append(dict(step=name, ok=ok, detail=str(detail), seconds=round(time.monotonic() - started, 1)))
        print(('PASS ' if ok else 'FAIL ') + name + (f' — {detail}' if detail else ''), flush=True)
        return ok
    return wrap


def bubble():
    return page.locator('.tut-bubble')


def at_step():
    m = re.search(r'(\d+)\s*/\s*(\d+)', bubble().locator('.tut-step').inner_text())
    return int(m.group(1))


def next_btn():
    bubble().locator('[data-tut="next"]').click()
    page.wait_for_timeout(350)


def wait_for(fn, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return
        page.wait_for_timeout(500)
    raise AssertionError(f'timed out waiting for {what}')


with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=not a.headed)
    ctx = browser.new_context(viewport=dict(width=1440, height=900), locale='ko-KR',
                              http_credentials=dict(username=a.user, password=a.password) if a.password else None)
    # Korean screen, language gate answered; the tutorial prompt is left to appear.
    # (the participant box is skipped: the script opens its own "check" session through the API)
    ctx.add_init_script("try{localStorage.setItem('pb-lang','ko');sessionStorage.setItem('pb-lang-chosen','ko');sessionStorage.setItem('pb-session-started','1');}catch(e){}")
    page = ctx.new_page()
    page.on('pageerror', lambda e: errors.append('pageerror: ' + str(e)[:200]))
    page.on('console', lambda m: errors.append('console: ' + m.text[:200]) if m.type == 'error' and '/llm/usage' not in m.text else None)
    page.on('dialog', lambda d: d.accept())

    @step('open a check session and load the page')
    def _():
        r = ctx.request.post(URL + '/session/start', data=dict(participant='check', note='check_session_ui.py', reset=True))
        assert r.ok, r.status
        page.goto(URL + '/?facilitator=1', wait_until='domcontentloaded')
        page.locator('.tut-choice').wait_for(timeout=30000)
        return r.json()['id']

    @step('start the tutorial')
    def _():
        page.locator('.tut-choice [data-choice="yes"]').click()
        bubble().wait_for(timeout=30000)
        assert at_step() == 1
        return bubble().locator('.tut-step').inner_text()

    @step('read-only steps 1-4')
    def _():
        for _ in range(4):
            next_btn()
        assert at_step() == 5, at_step()

    @step('nav buttons stay inside the bubble (feedback 2)')
    def _():
        box = bubble().bounding_box()
        for b in bubble().locator('.tut-nav button').all():
            bb = b.bounding_box()
            assert bb['x'] >= box['x'] - 1 and bb['x'] + bb['width'] <= box['x'] + box['width'] + 1, b.inner_text()
        return bubble().locator('[data-tut="next"]').inner_text()

    @step('step 5: the teammate report is posted in the channel; open it')
    def _():
        report = page.locator('#feed [data-report]').first
        wait_for(lambda: report.count() > 0, 10, 'report card')
        text = page.locator('#feed .pb-report p').first.inner_text()
        report.click()
        wait_for(lambda: at_step() == 6, 10, 'step 6')
        started = time.monotonic()
        wait_for(lambda: page.locator('#feed fieldset.opts').count() > 0 or page.locator('#feed .card', has_text='알려 주세요').count() > 0,
                 a.timeout, 'plans')
        assert page.locator('#feed fieldset.opts').count(), 'no plans: ' + page.locator('#feed').inner_text()[-300:]
        return f'{text} · plans after {time.monotonic() - started:.0f}s'

    @step('step 6-7: pick a plan and see the preview')
    def _():
        page.locator('#feed fieldset.opts label').first.click()
        wait_for(lambda: at_step() == 7, 5, 'step 7')
        next_btn()
        assert at_step() == 8

    @step('step 8-9: choose the plan, see it applied')
    def _():
        page.locator('#feed .cacts [data-select]').first.click()
        wait_for(lambda: at_step() == 9, 10, 'step 9')
        wait_for(lambda: page.locator('#feed .card.okc').count() > 0, 120, 'applied card')

    @step('step 10 and finish')
    def _():
        next_btn()
        assert at_step() == 10
        next_btn()
        assert page.locator('.tut-bubble').count() == 0

    @step('replay and skip: later steps say a skipped step must be done first (feedback 3, 4)')
    def _():
        page.locator('#tutorial-open').click()
        bubble().wait_for(timeout=60000)
        for _ in range(4):
            next_btn()
        seen = []
        for n in (5, 6, 7, 8, 9):
            assert at_step() == n, (n, at_step())
            body = bubble().inner_text()
            if n >= 6:
                assert '건너뛴 단계를 먼저' in body, f'step {n}: {body[:120]}'
                assert '협의하고 있어요' not in body and '이 안으로 결정’을 누르세요' not in body, f'step {n}'
            seen.append(n)
            next_btn()
        page.keyboard.press('Escape')
        assert page.locator('.tut-bubble').count() == 0
        return f'notice on steps {seen[1:]}'

    @step('facilitator panel opens (Ctrl+Shift+L)')
    def _():
        page.keyboard.press('Control+Shift+L')
        page.locator('#session-panel').wait_for(timeout=10000)
        assert page.locator('#session-panel a[href*="format=csv"]').count()
        page.locator('#session-panel [data-sp-close]').click()
        assert page.locator('#session-open').count(), 'no 세션 기록 button with ?facilitator=1'

    @step('session log has the tutorial, the screen actions and the report')
    def _():
        page.evaluate('window.PlanBeeSession.flush()')
        page.wait_for_timeout(800)
        data = ctx.request.get(URL + '/session/export?format=json').json()
        (out / 'session_log.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        (out / 'session_log.csv').write_text(ctx.request.get(URL + '/session/export?format=csv').text(), encoding='utf-8')
        types = {(e['source'], e['type']) for e in data['events']}
        need = {('tutorial', 'start'), ('tutorial', 'step'), ('tutorial', 'step_done'), ('tutorial', 'step_skip'), ('tutorial', 'end'),
                ('ui', 'report_open'), ('ui', 'plan_preview'), ('ui', 'plan_decide'),
                ('server', 'run_start'), ('server', 'pm_selection'), ('server', 'board_reset')}
        missing = need - types
        assert not missing, missing
        r = data['reports'][0]
        assert r['seconds_to_options'] is not None and r['applied'], r
        assert data['summary']['http_errors'] == 0, data['summary']
        return f"{len(data['events'])} events · plans in {r['seconds_to_options']}s · {r['llm_calls']} model calls"

    @step('end the check session (files saved, board reset)')
    def _():
        r = ctx.request.post(URL + '/session/end', data=dict(reset=True))
        assert r.ok, r.status
        return r.json()['folder']

    @step('no page errors')
    def _():
        assert not errors, errors[:3]

    browser.close()

ok = sum(r['ok'] for r in results)
lines = [f'# Session check · {URL}', '', f'{ok}/{len(results)} passed', '', '| # | step | result | detail | s |', '|---|---|---|---|---|']
lines += [f"| {i} | {r['step']} | {'PASS' if r['ok'] else 'FAIL'} | {r['detail'].replace('|', '/')} | {r['seconds']} |" for i, r in enumerate(results, 1)]
if errors:
    lines += ['', '## Page errors', ''] + [f'- {e}' for e in errors[:20]]
(out / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
print(f'\n{ok}/{len(results)} passed · {out.relative_to(ROOT)}')
sys.exit(0 if ok == len(results) else 1)
