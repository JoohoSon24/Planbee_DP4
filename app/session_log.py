"""DPM5 user sessions: one folder per participant, kept apart from every other participant.

    runs/sessions/<participant>_<YYYYMMDD-HHMMSS>/
        session.json      who, when it started and ended
        events.jsonl      one event per line: server, screen (ui) and tutorial, in time order of occurrence
        runs.json         every report of the session (copied before each Reset, so the tutorial run stays)
        transcripts/      the readable transcript of each report (b<board>_run<id>.md)
        <participant>_session.json / .csv   written when the session is ended

Events that arrive while no participant session is open go to a _no_participant_<time> folder,
so a forgotten start never mixes two people. The server's disk is temporary on a free host:
on Render, download the files before the service sleeps."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
KST = ZoneInfo('Asia/Seoul')
_lock = threading.RLock()
_mem: dict = {'session': None, 'seen': {}}
OPEN = ('running', 'awaiting_pm_selection', 'waiting_pm', 'waiting_confirm')
SAFE_ID = re.compile(r'[0-9A-Za-z가-힣_-]+')


def directory() -> Path:
    d = Path(os.environ.get('PLANBEE_SESSION_DIR', ROOT / 'runs' / 'sessions'))
    d.mkdir(parents=True, exist_ok=True)
    return d


def now() -> datetime:
    return datetime.now(KST)


def _slug(text: str) -> str:
    return re.sub(r'[^0-9A-Za-z가-힣_-]+', '-', text or '').strip('-')[:24] or 'P'


def folder(s: dict | None = None) -> Path:
    s = s or current()
    d = directory() / s['id']
    d.mkdir(parents=True, exist_ok=True)
    return d


def _write_meta(s: dict) -> None:
    (folder(s) / 'session.json').write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding='utf-8')
    if s.get('ended_at'):
        (directory() / 'current.json').unlink(missing_ok=True)
    else:
        (directory() / 'current.json').write_text(json.dumps(s, ensure_ascii=False), encoding='utf-8')


def current() -> dict:
    """The open session. With none open, a _no_participant folder catches whatever arrives."""
    with _lock:
        if _mem['session'] is None:
            f = directory() / 'current.json'
            if f.exists():
                try:
                    _mem['session'] = json.loads(f.read_text(encoding='utf-8'))
                except ValueError:
                    _mem['session'] = None
        if _mem['session'] is None:
            return start('', note='참가자 세션이 열리지 않은 동안의 기록', _auto=True)
        return _mem['session']


def start(participant: str, note: str = '', demo: str | None = None, usage: dict | None = None, _auto: bool = False) -> dict:
    with _lock:
        stamp = now()
        name = '_no_participant' if _auto else _slug(participant)
        sid = f"{name}_{stamp.strftime('%Y%m%d-%H%M%S')}"
        while (directory() / sid).exists():
            stamp += timedelta(seconds=1)
            sid = f"{name}_{stamp.strftime('%Y%m%d-%H%M%S')}"
        s = dict(id=sid, participant=None if _auto else participant, auto=_auto, note=note,
                 started_at=stamp.isoformat(timespec='seconds'), ended_at=None, demo=demo, board=1, usage_start=usage)
        _mem['session'] = s
        _mem['seen'] = {}
        _write_meta(s)
    log('server', 'session_auto_start' if _auto else 'session_start', participant=participant or None, note=note, demo=demo)
    return s


def _elapsed(s: dict, at: datetime) -> float:
    try:
        return round((at - datetime.fromisoformat(s['started_at'])).total_seconds(), 1)
    except (KeyError, ValueError, TypeError):
        return 0.0


def log(source: str, kind: str, run_id: int | None = None, at: datetime | None = None, **data) -> dict:
    """Append one event. source: server | ui | tutorial. `at` is when it happened (the browser's clock for screen events)."""
    with _lock:
        s = current()
        at = at or now()
        row = dict(t=at.isoformat(timespec='milliseconds'), elapsed_s=_elapsed(s, at), source=source, type=kind,
                   board=s.get('board', 1), run_id=run_id, data=data)
        with open(folder(s) / 'events.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + '\n')
        return row


def stamp() -> dict:
    """When a request arrived, for events logged after slow work (a report's first model calls)."""
    at = now()
    return dict(received_at=at.isoformat(timespec='milliseconds'), received_elapsed_s=_elapsed(current(), at))


def client_time(text: str | None) -> datetime | None:
    """The browser's time of a screen event, if it is a sane ISO time within ten minutes of the server's."""
    if not text:
        return None
    try:
        at = datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(KST)
    except ValueError:
        return None
    return at if abs((at - now()).total_seconds()) < 600 else None


def events(sid: str | None = None) -> list[dict]:
    f = directory() / (sid or current()['id']) / 'events.jsonl'
    if not f.exists():
        return []
    out = []
    for line in f.read_text(encoding='utf-8').splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return sorted(out, key=lambda e: e['t'])   # screen events arrive in batches; order by when they happened


# ---------- runs ----------
def _run_record(db, run) -> dict:
    from sqlalchemy import select
    from .models import Message
    from .candidates import engine
    rec = engine.response(run)
    rec['messages'] = [dict(id=m.id, k=m.k, frm=m.frm, to=m.to, act=m.act, round=m.round,
                            text=m.text or ' · '.join(str(x.get('t', '')) for x in (m.fields or [])),
                            basis=m.basis, pref=m.pref, say=m.say)
                       for m in db.scalars(select(Message).where(Message.run_id == run.id).order_by(Message.id))]
    return rec


def archive(db) -> dict:
    """Copy every report on the current board (and its transcript) into the session folder."""
    from sqlalchemy import select
    from .models import Run
    from . import runlogs
    with _lock:
        s = current()
        d = folder(s)
        f = d / 'runs.json'
        saved = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
        for run in db.scalars(select(Run).where(Run.kind == 'candidate').order_by(Run.id)):
            key = f"{s.get('board', 1)}:{run.id}"
            saved[key] = _run_record(db, run)
            src = runlogs.directory() / str(run.ctx.get('transcript_file') or '')
            if run.ctx.get('transcript_file') and src.is_file():
                (d / 'transcripts').mkdir(exist_ok=True)
                shutil.copyfile(src, d / 'transcripts' / f"b{s.get('board', 1)}_run{run.id}.md")
        f.write_text(json.dumps(saved, ensure_ascii=False, default=str), encoding='utf-8')
        return saved


def before_reset(db) -> None:
    with _lock:
        archive(db)
        s = current()
        log('server', 'board_reset')
        s['board'] = s.get('board', 1) + 1
        _mem['seen'] = {}
        _write_meta(s)


def save_run(db, run) -> None:
    """Keep the session's copy of one report up to date, so a server stop loses nothing."""
    from . import runlogs
    with _lock:
        s = current()
        d = folder(s)
        f = d / 'runs.json'
        saved = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
        saved[f"{s.get('board', 1)}:{run.id}"] = _run_record(db, run)
        f.write_text(json.dumps(saved, ensure_ascii=False, default=str), encoding='utf-8')
        src = runlogs.directory() / str(run.ctx.get('transcript_file') or '')
        if run.ctx.get('transcript_file') and src.is_file():
            (d / 'transcripts').mkdir(exist_ok=True)
            shutil.copyfile(src, d / 'transcripts' / f"b{s.get('board', 1)}_run{run.id}.md")


def track(run, action: str | None = None, db=None, **extra) -> None:
    """Log a run's status when it changes (the screen polls, so this records when each stage ended)."""
    if run is None or getattr(run, 'kind', None) != 'candidate':
        return
    ctx = run.ctx or {}
    key = (run.status, run.step, ctx.get('termination'))
    with _lock:
        if _mem['seen'].get(run.id) == key and not action:
            return
        _mem['seen'][run.id] = key
    if db is not None and (action or run.status != 'running'):
        try:
            save_run(db, run)
        except Exception as exc:   # the log never breaks the app
            log('server', 'log_error', run_id=run.id, error=str(exc)[:200])
    log('server', action or 'run_status', run_id=run.id, status=run.status, step=run.step,
        termination=ctx.get('termination'), options=len(ctx.get('final_candidates') or []),
        llm_calls=(ctx.get('llm_budget') or {}).get('used'), clarification=ctx.get('clarification'),
        issue=ctx.get('issue') if action == 'run_start' else None,
        # kept here too: runs.json keeps only the last run per id, and run ids restart when the scenario changes
        **({'model_error': str(ctx['model_error'])[:1500]} if ctx.get('model_error') else {}),
        **({'input_kind': ctx['input_kind'], 'read_as': ctx.get('read_as')} if ctx.get('input_kind') else {}), **extra)


# ---------- export ----------
def _summaries(evts: list[dict], runs: dict) -> list[dict]:
    """One row per report: when it was sent, when plans appeared, how it ended."""
    out = []
    by_run: dict = {}
    for e in evts:
        if e['source'] == 'server' and e.get('run_id') is not None:
            by_run.setdefault(f"{e['board']}:{e['run_id']}", []).append(e)
    for key, rec in runs.items():
        es = by_run.get(key, [])
        start = next((e for e in es if e['type'] == 'run_start'), None)
        sent_s = start and start['data'].get('received_elapsed_s', start['elapsed_s'])
        shown = next((e for e in es if e['data'].get('status') == 'awaiting_pm_selection'), None)
        ended = next((e for e in es if e['data'].get('status') and e['data'].get('status') not in OPEN), None)
        term = rec.get('termination')
        failed = rec.get('step') == 'candidate_failed' or (term and term not in (
            'applied', 'reverted', 'pm_stopped', 'pm_rejected', 'issue_needs_clarification', 'not_a_change',
            'needs_rule_relaxation', 'pm_closed'))
        board, rid = key.split(':')
        out.append(dict(
            board=int(board), run_id=int(rid), issue=rec.get('issue'), llm_mode=rec.get('llm_mode'),
            sent_at=start and start['data'].get('received_at', start['t']), sent_elapsed_s=sent_s,
            options_at=shown and shown['t'],
            seconds_to_options=round(shown['elapsed_s'] - sent_s, 1) if start and shown else None,
            options=len(rec.get('final_candidates') or []),
            ended_at=ended and ended['t'], status=rec.get('status'), termination=term,
            applied=term == 'applied' or any(e['data'].get('termination') == 'applied' for e in es),
            understood=term != 'issue_needs_clarification',
            failed=bool(failed),
            selected=(rec.get('pm_selection') or {}).get('candidate_id'),
            llm_calls=(rec.get('llm_budget') or {}).get('used'),
            clarification=rec.get('clarification')))
    return sorted(out, key=lambda r: (r['board'], r['run_id']))


def _meta(sid: str) -> dict:
    f = directory() / sid / 'session.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else dict(id=sid)


def export(db, usage: dict | None = None, sid: str | None = None) -> dict:
    """The open session by default; an earlier one by id (its runs as saved at its last reset or end)."""
    s = current()
    if sid and sid != s['id']:
        if not SAFE_ID.fullmatch(sid) or not (directory() / sid / 'events.jsonl').exists():
            raise FileNotFoundError(sid)
        f = directory() / sid / 'runs.json'
        runs = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
        s = _meta(sid)
        evts = events(sid)
        usage = s.get('usage_end')
    else:
        runs = archive(db)
        evts = events()
    rows = _summaries(evts, runs)
    summary = _summary(s, evts, rows)
    return dict(session=s, exported_at=now().isoformat(timespec='seconds'), summary=summary, reports=rows,
                usage_start=s.get('usage_start'), usage_end=usage, events=evts, runs=runs)


def _summary(s: dict, evts: list[dict], rows: list[dict]) -> dict:
    times = sorted(r['seconds_to_options'] for r in rows if r['seconds_to_options'] is not None)
    tutorial = [e for e in evts if e['source'] == 'tutorial']
    mid = len(times) // 2
    return dict(
        participant=s.get('participant'), reports=len(rows), live_reports=sum(r['llm_mode'] == 'live' for r in rows),
        failed=sum(r['failed'] for r in rows), understood=sum(r['understood'] for r in rows),
        applied=sum(r['applied'] for r in rows),
        median_seconds_to_options=(times[mid] if len(times) % 2 else round((times[mid - 1] + times[mid]) / 2, 1)) if times else None,
        http_errors=sum(e['type'] == 'http_error' for e in evts),
        ui_errors=sum(e['type'] == 'ui_error' for e in evts),
        tutorial_steps_skipped=sum(e['type'] == 'step_skip' for e in tutorial),
        tutorial_finished=any(e['type'] == 'end' and e['data'].get('reason') == 'finished' for e in tutorial),
        duration_s=evts[-1]['elapsed_s'] if evts else 0)


def to_csv(data: dict) -> str:
    """The report rows, then the events, in one file."""
    buf = io.StringIO()
    w = csv.writer(buf)
    s = data['session']
    w.writerow(['session', s['id'], 'participant', s.get('participant'), 'started_at', s.get('started_at'), 'ended_at', s.get('ended_at')])
    w.writerow([])
    w.writerow(['# reports'])
    cols = ['board', 'run_id', 'issue', 'llm_mode', 'sent_at', 'seconds_to_options', 'options', 'status',
            'termination', 'applied', 'understood', 'failed', 'selected', 'llm_calls', 'clarification']
    w.writerow(cols)
    for r in data['reports']:
        w.writerow([r.get(c) for c in cols])
    w.writerow([])
    w.writerow(['# events'])
    w.writerow(['t', 'elapsed_s', 'source', 'type', 'board', 'run_id', 'data'])
    for e in data['events']:
        w.writerow([e['t'], e['elapsed_s'], e['source'], e['type'], e['board'], e.get('run_id'),
                    json.dumps(e.get('data') or {}, ensure_ascii=False)])
    return '﻿' + buf.getvalue()   # BOM so Excel reads Korean


def save_files(db, usage: dict | None = None, sid: str | None = None) -> dict:
    """Write <participant>_session.json and .csv into the session's folder (the open one by default)."""
    data = export(db, usage=usage, sid=sid)
    s = data['session']
    d = directory() / s['id']
    name = s.get('participant') and _slug(s['participant']) or s['id']
    (d / f'{name}_session.json').write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    (d / f'{name}_session.csv').write_text(to_csv(data), encoding='utf-8')
    return data


def end(db, usage: dict | None = None) -> dict:
    """Close the open session: final files in its folder. The next event opens a _no_participant folder."""
    with _lock:
        s = current()
        log('server', 'session_end')
        s['ended_at'] = now().isoformat(timespec='seconds')
        s['usage_end'] = usage
        _write_meta(s)
        data = save_files(db, usage)
        _mem['session'] = None
        _mem['seen'] = {}
        try:
            where = str(folder(s).relative_to(ROOT))
        except ValueError:
            where = str(folder(s))
        return dict(session=s, folder=where, summary=data['summary'])


def sessions() -> list[dict]:
    """Participant sessions for the facilitator panel (gaps without a report are left out)."""
    return [x for x in list_sessions(include_auto=True) if not x['auto'] or x['reports']]


TRASH = '_trash'


def _root(trash: bool) -> Path:
    d = directory() / TRASH if trash else directory()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _check(sid: str, trash: bool = False) -> Path:
    d = _root(trash) / sid
    if not SAFE_ID.fullmatch(sid or '') or sid == TRASH or not (d / 'events.jsonl').exists():
        raise FileNotFoundError(sid)
    return d


def list_sessions(include_auto: bool = False, trash: bool = False) -> list[dict]:
    """One row per session folder: who, when, how long, and its report numbers."""
    cur = (_mem.get('session') or {}).get('id')
    out = []
    for d in sorted(_root(trash).iterdir()):
        if not d.is_dir() or d.name == TRASH or not (d / 'events.jsonl').exists():
            continue
        m = json.loads((d / 'session.json').read_text(encoding='utf-8')) if (d / 'session.json').exists() else dict(id=d.name)
        if m.get('auto') and not include_auto:
            continue
        evts = []
        for line in (d / 'events.jsonl').read_text(encoding='utf-8').splitlines():
            try:
                evts.append(json.loads(line))
            except ValueError:
                pass
        evts.sort(key=lambda e: e['t'])
        runs = json.loads((d / 'runs.json').read_text(encoding='utf-8')) if (d / 'runs.json').exists() else {}
        sm = _summary(m, evts, _summaries(evts, runs))
        out.append(dict(id=d.name, participant=m.get('participant'), auto=bool(m.get('auto')), note=m.get('note') or '',
                        excluded=bool(m.get('excluded')), started_at=m.get('started_at'), ended_at=m.get('ended_at'),
                        current=d.name == cur, events=len(evts), saved=any(d.glob('*_session.json')),
                        **{k: sm[k] for k in ('reports', 'live_reports', 'applied', 'failed', 'understood',
                                              'median_seconds_to_options', 'tutorial_finished', 'tutorial_steps_skipped',
                                              'http_errors', 'duration_s')}))
    return sorted(out, key=lambda x: x.get('started_at') or '')


def update(sid: str, participant: str | None = None, note: str | None = None, excluded: bool | None = None) -> dict:
    """Fix a participant id or note, or leave a session out of the totals (pilot, check). The folder keeps its name."""
    with _lock:
        d = _check(sid)
        m = json.loads((d / 'session.json').read_text(encoding='utf-8')) if (d / 'session.json').exists() else dict(id=sid)
        changes = {k: v for k, v in dict(participant=participant, note=note, excluded=excluded).items() if v is not None}
        m.update(changes)
        if participant:
            m['auto'] = False
        cur = _mem.get('session')
        if cur and cur.get('id') == sid:
            cur.update(changes)
            if participant:
                cur['auto'] = False
            m = cur
            _write_meta(cur)
        else:
            (d / 'session.json').write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding='utf-8')
    log('server', 'session_edit', target=sid, **changes)
    return m


def finish(db, sid: str) -> dict:
    """End a session that was never ended (its files written). The open one is ended the usual way."""
    if (_mem.get('session') or {}).get('id') == sid:
        return end(db)
    d = _check(sid)
    m = _meta(sid)
    if not m.get('ended_at'):
        m['ended_at'] = max((e['t'] for e in events(sid)), default=now().isoformat(timespec='seconds'))
        (d / 'session.json').write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding='utf-8')
    save_files(db, sid=sid)
    return m


def trash(sid: str) -> None:
    """Move a session folder to runs/sessions/_trash/ (restore puts it back). The open session can't be moved."""
    if (_mem.get('session') or {}).get('id') == sid:
        raise ValueError('지금 열린 세션은 휴지통으로 옮길 수 없어요. 먼저 끝내 주세요.')
    shutil.move(str(_check(sid)), str(_root(True) / sid))


def restore(sid: str) -> None:
    if (directory() / sid).exists():
        raise ValueError('같은 이름의 세션이 이미 있어요.')
    shutil.move(str(_check(sid, trash=True)), str(directory() / sid))


def all_reports_csv() -> str:
    """Every report of every counted session (not left out, not without a participant), one row each."""
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ['participant', 'session', 'board', 'run_id', 'issue', 'llm_mode', 'sent_at', 'seconds_to_options', 'options',
            'status', 'termination', 'applied', 'understood', 'failed', 'selected', 'llm_calls', 'clarification']
    w.writerow(cols)
    for x in list_sessions():
        if x['excluded']:
            continue
        evts = events(x['id'])
        f = directory() / x['id'] / 'runs.json'
        runs = json.loads(f.read_text(encoding='utf-8')) if f.exists() else {}
        for r in _summaries(evts, runs):
            w.writerow([x['participant'], x['id']] + [r.get(c) for c in cols[2:]])
    return '\ufeff' + buf.getvalue()


def sessions_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ['participant', 'id', 'started_at', 'ended_at', 'duration_s', 'excluded', 'reports', 'live_reports', 'applied',
            'failed', 'understood', 'median_seconds_to_options', 'tutorial_finished', 'tutorial_steps_skipped', 'http_errors', 'note']
    w.writerow(cols)
    for x in list_sessions():
        w.writerow([x.get(c) for c in cols])
    return '\ufeff' + buf.getvalue()


def zip_all() -> bytes:
    """All participant session folders (not the trash, not gaps without a participant) in one zip."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('sessions.csv', sessions_csv())
        z.writestr('all_reports.csv', all_reports_csv())
        for x in list_sessions():
            for f in (directory() / x['id']).rglob('*'):
                if f.is_file():
                    z.write(f, f"{x['id']}/{f.relative_to(directory() / x['id'])}")
    return buf.getvalue()
