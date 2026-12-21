"""Portable, append-only JSON records. This module has no SQLite runtime dependency."""
import calendar
import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))


def now():
    return datetime.now(timezone.utc).isoformat()


def date(value):
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result
    except (ValueError, TypeError):
        return None


def expiry(value):
    stamp = date(value)
    if stamp is None:
        return None
    local = stamp.astimezone(IST)
    month = local.year * 12 + local.month - 1 + 3
    year, month = divmod(month, 12)
    month += 1
    return local.replace(year=year, month=month, day=min(local.day, calendar.monthrange(year, month)[1])).astimezone(timezone.utc).isoformat()


def village_key(village):
    return '/'.join(str(village[k]) for k in ('district_code', 'tahasil_code', 'village_code'))


def record_key(village, khata):
    return village_key(village) + '/' + str(khata).strip()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('wb') as handle:
        handle.write(encode(value))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def allocation_patch(before, after):
    """Represent a queue pop/transfer as a small splice, not a whole task list."""
    prefix=0
    while prefix<min(len(before),len(after)) and before[prefix]==after[prefix]:prefix+=1
    suffix=0
    while suffix<min(len(before),len(after))-prefix and before[-1-suffix]==after[-1-suffix]:suffix+=1
    return {'offset':prefix,'remove':len(before)-prefix-suffix,'add':after[prefix:len(after)-suffix if suffix else len(after)]}


def apply_allocations(state, patches):
    for lane,patch in patches.items():
        queue=state.setdefault('allocations',{}).setdefault(lane,[])
        queue[patch['offset']:patch['offset']+patch['remove']]=patch['add']


class FolderLock:
    def __init__(self, root):
        self.root, self.handle = Path(root), None

    def acquire(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.handle = (self.root / '.writer.lock').open('a+b')
        try:
            self.handle.seek(0)
            if not self.handle.read(1):
                self.handle.write(b'0')
                self.handle.flush()
            self.handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            self.handle = None
            raise RuntimeError('Another Bhulekh application owns this portable data folder')

    def release(self):
        if self.handle:
            self.handle.close()
            self.handle = None


def read_lines(path, repair=False):
    """Only an incomplete final append can be repaired; interior damage is fatal."""
    path = Path(path)
    if not path.exists():
        return
    with path.open('rb') as handle:
        offset = 0
        for line in handle:
            start = offset
            offset += len(line)
            try:
                item = json.loads(line)
                if not line.endswith(b'\n'):
                    raise ValueError('Uncommitted final line')
            except (ValueError, UnicodeDecodeError):
                if handle.read(1):
                    raise RuntimeError(f'Interior JSON corruption in {path} at byte {start}')
                if not repair:
                    return
                quarantine = path.with_name(path.name + f'.torn-{time.time_ns()}')
                quarantine.write_bytes(line)
                with path.open('r+b') as target:
                    target.truncate(start)
                    target.flush()
                    os.fsync(target.fileno())
                return
            yield item


class JsonStore:
    def __init__(self, root, read_only=False, snapshot_interval=100):
        self.root = Path(root)
        self.read_only = read_only
        self.snapshot_interval = max(1, int(snapshot_interval))
        self.latest, self.versions, self.session_cache = {}, set(), {}
        self.index_dirty, self.index_updates = set(), 0
        self.last_index_flush = time.monotonic()
        for name in ('records', 'manifests', 'sessions', 'indexes', 'exports'):
            if not read_only: (self.root / name).mkdir(parents=True, exist_ok=True)
        for path in (self.root / 'records').rglob('*.jsonl'):
            for item in read_lines(path, repair=not read_only):
                self._index(item)

    def _index(self, item):
        self.versions.add(item['version_id'])
        key = item['record_key']
        old = self.latest.get(key)
        if old is None or (date(item.get('fetched_at')) or datetime.min.replace(tzinfo=timezone.utc)) >= (date(old.get('fetched_at')) or datetime.min.replace(tzinfo=timezone.utc)):
            self.latest[key] = item

    def fresh(self, key, assessment):
        item = self.latest.get(key)
        return bool(item and item.get('identity_verified',False) and date(item.get('expires_at')) and date(assessment) < date(item['expires_at']))

    def save_records(self, records):
        if self.read_only: raise RuntimeError('Read-only JSON store')
        handles, touched, written = {}, set(), set()
        try:
            for item in records:
                if item['version_id'] in self.versions or item['version_id'] in written:
                    continue
                path = self.root / 'records' / village_key(item['village']) / 'ror.jsonl'
                path.parent.mkdir(parents=True, exist_ok=True)
                if path not in handles:
                    handles[path] = path.open('ab')
                handles[path].write(encode(item) + b'\n')
                written.add(item['version_id'])
                touched.add(village_key(item['village']))
            for handle in handles.values():
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            for handle in handles.values():
                handle.close()
        for item in records:
            self._index(item)
        self.index_dirty.update(touched)
        self.index_updates += len(records)
        # Indexes are rebuildable. Avoid rewriting a growing village index for
        # every khata; record durability comes from the fsynced append above.
        if self.index_updates >= 100 or time.monotonic()-self.last_index_flush >= 5:
            self.flush_indexes()

    def flush_indexes(self):
        for key in self.index_dirty:
            items = {k: {'version_id': v['version_id'], 'fetched_at': v.get('fetched_at'), 'expires_at': v.get('expires_at'), 'identity_verified':v.get('identity_verified',False)} for k, v in self.latest.items() if village_key(v['village']) == key}
            atomic_json(self.root / 'indexes' / key / 'latest.json', items)
        self.index_dirty.clear()
        self.index_updates = 0
        self.last_index_flush = time.monotonic()

    def checkpoint(self, session):
        if self.read_only: raise RuntimeError('Read-only JSON store')
        sid = session['id']
        folder = self.root / 'sessions' / sid
        folder.mkdir(parents=True, exist_ok=True)
        previous = self.session_cache.get(sid)
        if previous is None:
            event = {'full': session}
        else:
            event = {'changes': {k: v for k, v in session.items() if k != 'tasks' and previous.get(k) != v},
                     'tasks': {k: v for k, v in session['tasks'].items() if previous.get('tasks', {}).get(k) != v}}
        # Commit small deltas rather than rewriting the entire task list per save.
        with (folder / 'journal.jsonl').open('ab') as handle:
            handle.write(encode(event) + b'\n')
            handle.flush()
            os.fsync(handle.fileno())
        if previous is None or session.get('revision', 0) % self.snapshot_interval == 0 or session['status'] != 'running':
            self._snapshot(folder,session)
        self.session_cache[sid] = session
        if session['status'] != 'running': self.flush_indexes()

    def load_session(self, sid):
        path = self.root / 'sessions' / sid
        latest = json.loads((path/'state.json').read_text(encoding='utf-8')) if (path/'state.json').exists() else None
        for item in read_lines(path / 'journal.jsonl', repair=not self.read_only):
            if 'full' in item:
                if latest is None or item['full'].get('revision',0)>latest.get('revision',0):latest=item['full']
            elif latest is not None and item['changes'].get('revision',0)>latest.get('revision',0):
                latest.update(item['changes'])
                latest['tasks'].update(item['tasks'])
                apply_allocations(latest,item.get('allocation_changes',{}))
        if latest is None and (path / 'state.json').exists():
            latest = json.loads((path / 'state.json').read_text(encoding='utf-8'))
        if latest is None:
            raise KeyError('Session not found')
        self.session_cache[sid] = latest
        return latest

    def checkpoint_delta(self, payload):
        sid=payload['id']
        state=self.session_cache.get(sid)
        if state is None: state=self.load_session(sid)
        event={'changes':payload['changes'],'tasks':payload['tasks'],'allocation_changes':payload.get('allocation_changes',{})}
        folder=self.root/'sessions'/sid
        with (folder/'journal.jsonl').open('ab') as handle:
            handle.write(encode(event)+b'\n');handle.flush();os.fsync(handle.fileno())
        state.update(payload['changes']);state['tasks'].update(payload['tasks'])
        apply_allocations(state,event['allocation_changes'])
        if state.get('revision',0)%self.snapshot_interval==0 or state['status']!='running':self._snapshot(folder,state)
        if state['status']!='running':self.flush_indexes()

    def _snapshot(self,folder,state):
        # Snapshot first, then atomically compact the journal. Recovery starts
        # from that snapshot, so either old or new journal is safe after a crash.
        atomic_json(folder/'state.json',state)
        temporary=folder/'journal.jsonl.tmp'
        with temporary.open('wb') as handle:
            handle.write(encode({'full':state})+b'\n');handle.flush();os.fsync(handle.fileno())
        os.replace(temporary,folder/'journal.jsonl')

    def sessions(self):
        result = []
        for path in (self.root / 'sessions').glob('*/state.json'):
            item = json.loads(path.read_text(encoding='utf-8'))
            result.append({k: item.get(k) for k in ('id', 'created_at', 'status', 'stage', 'reason')})
        return sorted(result, key=lambda s: s['created_at'], reverse=True)

    def manifest(self, village, khatas):
        if self.read_only: raise RuntimeError('Read-only JSON store')
        atomic_json(self.root / 'manifests' / village_key(village) / 'khatas.json', {'village': village, 'discovered_at': now(), 'khatas': khatas})


def make_record(village, khata, data, session_id, timestamp=None, version_id=None):
    stamp = timestamp or now()
    key = record_key(village, khata)
    return {'schema_version': 1, 'identity_verified':True, 'record_key': key, 'version_id': version_id or hashlib.sha256((key + session_id + stamp).encode()).hexdigest(),
            'village': village, 'khata': str(khata).strip(), 'source_value': data.get('request_value',str(khata)), 'session_id': session_id,
            'fetched_at': stamp, 'expires_at': expiry(stamp), 'source_url': data.get('source_url'), 'data': data}
