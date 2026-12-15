"""Deterministic two-stage scheduling. Active and committed records never move."""
from src.portable_store import now, record_key, village_key


class Dispatcher:
    def __init__(self, session):
        self.state = session
        self.workers = session['config']['workers']
        self.state.setdefault('allocations', {str(i): [] for i in range(1, self.workers + 1)})
        self.state.setdefault('ready_villages', [])

    def register(self, village, khatas, fresh):
        key = village_key(village)
        self.state['villages'][key]['status'] = 'discovered'
        self.state['villages'][key]['count'] = len(khatas)
        for entry in khatas:
            raw=entry['text'] if isinstance(entry,dict) else entry
            wire=entry['value'] if isinstance(entry,dict) else raw
            ident = record_key(village, raw)
            self.state['tasks'][ident] = {'key': ident, 'village': village, 'khata': raw, 'request_value':wire, 'status': 'reused' if fresh(ident) else 'pending', 'attempts': 0, 'owner': None, 'token': None, 'error': ''}
        self.state['ready_villages'].append(key)
        self.assign_villages()
        self.finish_discovery()

    def discovery_failed(self, village, error):
        item = self.state['villages'][village_key(village)]
        item.update(status='unresolved', error=error)
        self.finish_discovery()

    def assign_villages(self):
        if self.state['stage'] != 'discovery': return
        for worker in range(1, self.workers + 1):
            lane = str(worker)
            if lane in self.state.get('disabled_workers',[]): continue
            active = any(t['owner'] == lane and t['status'] in ('inflight','saving') for t in self.state['tasks'].values())
            allocation = [k for k in self.state['allocations'][lane] if self.state['tasks'][k]['status'] == 'pending']
            self.state['allocations'][lane] = allocation
            if active or allocation: continue
            while self.state['ready_villages']:
                key = self.state['ready_villages'].pop(0)
                pending = [k for k,t in self.state['tasks'].items() if village_key(t['village']) == key and t['status'] == 'pending']
                if pending:
                    self.state['allocations'][lane] = pending
                    for k in pending: self.state['tasks'][k]['owner'] = lane
                    break

    def finish_discovery(self):
        if self.state['stage'] == 'discovery' and all(v['status'] in ('discovered','unresolved') for v in self.state['villages'].values()):
            self.state['stage'] = 'balanced'
            self.state['transition_count'] += 1
            self.state['ready_villages'] = []
            self.balance()

    def balance(self):
        pending = [k for k,t in self.state['tasks'].items() if t['status'] == 'pending']
        self.state['allocations'] = {str(i): [] for i in range(1,self.workers+1)}
        # Equal unstarted quotas; active requests remain reserved to their owners.
        grouped = {}
        for key in pending:
            grouped.setdefault(village_key(self.state['tasks'][key]['village']), []).append(key)
        available=[str(i) for i in range(1,self.workers+1) if str(i) not in self.state.get('disabled_workers',[])]
        if not available: return
        quotient, remainder = divmod(len(pending), len(available))
        quotas={lane:quotient+(i<remainder) for i,lane in enumerate(available)}
        # Keep the village of an active request at the front of that lane.
        # On later redistribution, prefer its most recently processed village.
        for lane in available:
            owned=[t for t in self.state['tasks'].values() if t['owner']==lane]
            active=next((t for t in owned if t['status'] in ('inflight','saving')),None)
            recent=max(owned,key=lambda t:t.get('last_started',''),default=None)
            preferred=active or recent
            group=grouped.get(village_key(preferred['village']),[]) if preferred else []
            count=min(quotas[lane],len(group))
            self.state['allocations'][lane].extend(group[:count]);del group[:count]
        for worker,lane in enumerate(available,1):
            allocation=self.state['allocations'][lane]
            for group in grouped.values():
                count=min(quotas[lane]-len(allocation),len(group))
                allocation.extend(group[:count]);del group[:count]
                if len(allocation)==quotas[lane]:break
            for key in allocation:self.state['tasks'][key]['owner']=lane

    def next(self, lane):
        lane = str(lane)
        if self.state['stage'] == 'discovery': self.assign_villages()
        allocation = self.state['allocations'][lane]
        while allocation and self.state['tasks'][allocation[0]]['status'] != 'pending': allocation.pop(0)
        if not allocation and self.state['stage'] == 'balanced':
            donor = max(self.state['allocations'], key=lambda k: len(self.state['allocations'][k]))
            other = self.state['allocations'][donor]
            if other:
                final_village = village_key(self.state['tasks'][other[-1]]['village'])
                block_size = 0
                for key in reversed(other):
                    if village_key(self.state['tasks'][key]['village']) != final_village: break
                    block_size += 1
                count = min(block_size, max(1, len(other)//2))
                allocation.extend(other[-count:]); del other[-count:]
                for key in allocation: self.state['tasks'][key]['owner'] = lane
        if not allocation: return None
        key = allocation.pop(0)
        task = self.state['tasks'][key]
        task.update(status='inflight', owner=lane)
        return task

    def retry_ready(self):
        if self.state['stage'] != 'balanced': return False
        if any(t['status'] in ('pending','inflight','saving') for t in self.state['tasks'].values()): return False
        deferred = [t for t in self.state['tasks'].values() if t['status'] == 'deferred']
        for task in deferred:
            task.update(status='pending', owner=None)
        if deferred: self.balance()
        return bool(deferred)

    def terminal(self):
        return self.state['stage'] == 'balanced' and all(t['status'] in ('done','reused','unresolved') for t in self.state['tasks'].values())

    def metrics(self):
        tasks = list(self.state['tasks'].values())
        count = lambda status: sum(t['status'] == status for t in tasks)
        saved, reused, unresolved = count('done'), count('reused'), count('unresolved')
        return {'assigned': len(tasks), 'saved': saved, 'reused': reused, 'remaining': len(tasks)-saved-reused-unresolved,
                'unresolved': unresolved, 'villages_discovered': sum(v['status']=='discovered' for v in self.state['villages'].values()),
                'villages_unresolved': sum(v['status']=='unresolved' for v in self.state['villages'].values()),
                'villages_total': len(self.state['villages']), 'provisional': self.state['stage']=='discovery'}
