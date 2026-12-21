import catalog from './catalog_index.js';
import { CloudRun } from './cloud_run.js';
import { formatCard, jobButton } from './telegram_ui.js';

const ALARM_MS = 15_000;
const START_GRACE_MS = 180_000;
const MAX_VILLAGES = 500;
const MAX_QUEUED_REQUESTS = 500;

function expandSelection(selection) {
  const keys = new Set();
  for (const value of selection) {
    const whole = /^TAHASIL:(\d+)\/(\d+)$/.exec(value);
    if (whole) {
      const [district, tahasil] = whole.slice(1);
      for (const [village] of catalog.villages[`${district}/${tahasil}`] || []) {
        keys.add(`${district}/${tahasil}/${village}`);
      }
    } else {
      const match = /^(\d+)\/(\d+)\/(\d+)$/.exec(value);
      if (match && catalog.villages[`${match[1]}/${match[2]}`]?.some(([id]) => String(id) === match[3])) keys.add(value);
    }
    if (keys.size > MAX_VILLAGES) break;
  }
  return [...keys];
}

export class CloudJobs {
  constructor(ctx, env) {
    this.storage = ctx.storage;
    this.env = env;
    this.provider = new CloudRun(env);
    this.concurrency = Math.max(1, Math.min(Number.parseInt(env.CLOUD_RUN_CONCURRENT_JOBS, 10) || 4, 50));
  }

  async fetch(request) {
    const command = await request.json();
    const result = await this.storage.transaction(tx => this.update(tx, command));
    if (result.notice) await this.notify(result.notice, "Stopped before starting.");
    if (result.schedule) await this.schedule(1);
    const { notice, ...response } = result;
    return Response.json(response);
  }

  async schedule(delay) {
    const at = Date.now() + delay;
    const existing = await this.storage.getAlarm();
    if (existing === null || existing <= Date.now() || existing > at) await this.storage.setAlarm(at);
  }

  async update(tx, cmd) {
    const selectionKey = `selection:${cmd.chat}`;
    if (cmd.action === 'selection' || cmd.action === 'select') {
      const selection = await tx.get(selectionKey) || { villages: [], revision: 0 };
      if (cmd.action === 'selection') return selection;
      if (cmd.revision !== selection.revision) return { error: 'Selection changed. Please tap again.' };
      await tx.put(selectionKey, { villages: cmd.villages, revision: selection.revision + 1 });
      return { ok: true };
    }

    const key = `job:${cmd.id}`;
    const job = await tx.get(key);
    if (cmd.action === 'start') {
      if (job) return { error: 'This download was already submitted.' };
      if (await tx.get(`owner:${cmd.owner}`)) return { error: 'You already have a queued or running download.' };
      const selection = await tx.get(selectionKey);
      if (!selection?.villages.length || selection.revision !== cmd.revision) {
        return { error: 'Selection changed. Check your villages and tap Start Download again.' };
      }
      const villages = expandSelection(selection.villages);
      if (!villages.length) return { error: 'Select at least one valid village.' };
      if (villages.length > MAX_VILLAGES) return { error: `Select up to ${MAX_VILLAGES} villages per download.` };
      const attached = await this.attachToActiveJob(tx, cmd, villages);
      if (attached) {
        await tx.put(selectionKey, { villages: [], revision: selection.revision + 1 });
        return attached;
      }
      const result = await this.enqueue(tx, { id: cmd.id, owner: cmd.owner, inputs: cmd.inputs, villages, generation: 0, checkpoints: {}, subscribers: [] });
      if (result.ok) await tx.put(selectionKey, { villages: [], revision: selection.revision + 1 });
      return result;
    }
    if (!job) return { error: 'Download session not found.' };
    if (cmd.runner) return this.runnerCommand(tx, job, cmd);
    const isSubscriber = Array.isArray(job.subscribers) && job.subscribers.some(s => s.owner === cmd.owner && s.chat_id === cmd.chat);
    if (job.owner !== cmd.owner || job.inputs.chat_id !== cmd.chat) {
      if (isSubscriber && cmd.action === 'stop') {
        job.subscribers = job.subscribers.filter(s => !(s.owner === cmd.owner && s.chat_id === cmd.chat));
        await tx.put(key, job);
        if (await tx.get(`owner:${cmd.owner}`) === job.id) await tx.delete(`owner:${cmd.owner}`);
        return { ok: true, unsubscribed: true };
      }
      return { error: 'This download belongs to another operator.' };
    }

    if (cmd.action === 'stop' || cmd.action === 'force') {
      if (cmd.action === 'force' && cmd.generation !== job.generation) return { error: 'This run is no longer current.' };
      if (job.status === 'queued') {
        await this.finish(tx, job, 'stopped');
        return { ok: true, schedule: true, notice: job };
      }
      if (!['starting', 'running'].includes(job.status)) return { error: 'This download is no longer running.' };
      // Stop is cooperative. Never kill an execution while a village's data is being committed.
      job.stop = true;
      await tx.put(key, job);
      return { ok: true };
    }
    if (cmd.action === 'new') {
      if (await tx.get(`owner:${cmd.owner}`)) return { error: 'Stop your current download before starting a new session.' };
      const selection = await tx.get(selectionKey) || { revision: 0 };
      await tx.put(selectionKey, { villages: [], revision: selection.revision + 1 });
      if (!['completed', 'completed_with_unresolved'].includes(job.status)) {
        job.status = 'abandoned';
        await tx.put(key, job);
      }
      return { ok: true };
    }
    if (!['resume', 'restart', 'retry', 'files'].includes(cmd.action) || job.status === 'abandoned') {
      return { error: 'This action is unavailable for this download.' };
    }
    if (await tx.get(`owner:${cmd.owner}`)) return { error: 'You already have a queued or running download.' };
    if (cmd.action === 'restart') job.checkpoints = {};
    if (cmd.action === 'resume' && ['completed', 'completed_with_unresolved'].includes(job.status)) return { error: 'Use Get files for a completed download.' };
    if (cmd.action === 'retry' && job.status !== 'completed_with_unresolved') {
      return { error: 'This download has no unresolved completion to retry.' };
    }
    return this.enqueue(tx, job, cmd.action);
  }

  async attachToActiveJob(tx, cmd, villages) {
    const active = await tx.get('active') || [];
    const targetSet = new Set(villages);
    for (const activeId of active) {
      const existing = await tx.get(`job:${activeId}`);
      if (!existing || !['starting', 'running'].includes(existing.status) || existing.stop) continue;
      if (existing.inputs?.export_mode !== cmd.inputs?.export_mode) continue;
      if (existing.villages.length !== targetSet.size || !existing.villages.every(v => targetSet.has(v))) continue;
      const subscribers = Array.isArray(existing.subscribers) ? existing.subscribers : [];
      if (!subscribers.some(s => s.chat_id === cmd.inputs.chat_id)) {
        subscribers.push({
          owner: cmd.owner,
          chat_id: cmd.inputs.chat_id,
          status_message_id: cmd.inputs.status_message_id,
          joined_at: Date.now(),
        });
      }
      existing.subscribers = subscribers;
      await tx.put(`job:${activeId}`, existing);
      await tx.put(`owner:${cmd.owner}`, activeId);
      return {
        ok: true,
        attached: true,
        job_id: activeId,
        generation: existing.generation,
        message: 'Downloading is in progress. You will receive the file as soon as it finishes.',
      };
    }
    return null;
  }

  async enqueue(tx, job, action = 'start') {
    const queue = await tx.get('queue') || [];
    if (queue.length >= MAX_QUEUED_REQUESTS) return { error: 'The queue is full. Your village selection is saved.' };
    const next = { ...job, action, generation: job.generation + 1, status: 'queued',
      stop: false, execution: null, lease: null, leases: [], startedAt: null, attempts: 0,
      subscribers: Array.isArray(job.subscribers) ? job.subscribers : [] };
    await tx.put(`job:${job.id}`, next);
    await tx.put(`owner:${job.owner}`, job.id);
    await tx.put('queue', [...queue, job.id]);
    return { ok: true, generation: next.generation, schedule: true };
  }

  async runnerCommand(tx, job, cmd) {
    const leases = Array.isArray(job.leases) ? job.leases : (job.lease ? [job.lease] : []);
    if (job.generation !== cmd.generation ||
        !/^[a-z][a-z0-9-]{0,62}$/.test(cmd.execution || '') ||
        (job.execution && job.execution !== cmd.execution)) {
      return { error: 'This execution no longer owns the download.' };
    }
    if (!['starting', 'running'].includes(job.status)) {
      if (cmd.action === 'finish' && job.execution === cmd.execution && !leases.length) return { ok: true };
      return { error: 'This execution no longer owns the download.' };
    }
    const key = `job:${job.id}`;
    if (cmd.action === 'claim') {
      job.execution = cmd.execution;
      job.status = 'running';
      await tx.put(key, job);
      return { ok: true, stop: job.stop, job, subscribers: job.subscribers || [] };
    }
    if (!job.execution) return { error: 'Execution must claim the download first.' };
    if (cmd.action === 'poll') return { ok: true, stop: job.stop, subscribers: job.subscribers || [] };
    if (cmd.action === 'finish') {
      if (!['completed', 'completed_with_unresolved', 'paused', 'stopped', 'failed'].includes(cmd.status)) {
        return { error: 'Invalid job status.' };
      }
      await this.finish(tx, job, job.stop ? 'stopped' : cmd.status);
      return { ok: true, schedule: true };
    }
    if (!job.villages.includes(cmd.village)) return { error: 'Village does not belong to this download.' };
    const lock = `village:${cmd.village}`;
    if (cmd.action === 'acquire') {
      if (job.stop) return { stop: true, subscribers: job.subscribers || [] };
      const holder = await tx.get(lock);
      if (holder && holder !== job.id) return { acquired: false, subscribers: job.subscribers || [] };
      await tx.put(lock, job.id);
      if (!leases.includes(cmd.village)) leases.push(cmd.village);
      job.leases = leases;
      job.lease = leases[0] || null;
      await tx.put(key, job);
      return { acquired: true, checkpoint: job.checkpoints[cmd.village] || null, subscribers: job.subscribers || [] };
    }
    if (cmd.action === 'release' && !leases.includes(cmd.village)) return { ok: true, stop: job.stop };
    if (!leases.includes(cmd.village) || await tx.get(lock) !== job.id) return { error: 'Execution does not hold the village lock.' };
    if (cmd.action === 'checkpoint') {
      if (!/^[a-f0-9]{32}$/.test(cmd.session_id)) return { error: 'Invalid checkpoint session.' };
      job.checkpoints[cmd.village] = { session: cmd.session_id, status: cmd.status };
    } else if (cmd.action === 'release') {
      await tx.delete(lock);
      job.leases = leases.filter(v => v !== cmd.village);
      job.lease = job.leases[0] || null;
    } else {
      return { error: 'Unknown Cloud Run action.' };
    }
    await tx.put(key, job);
    return { ok: true, stop: job.stop, subscribers: job.subscribers || [] };
  }

  async finish(tx, job, status) {
    const active = await tx.get('active') || [];
    const queue = await tx.get('queue') || [];
    const leases = Array.isArray(job.leases) ? job.leases : (job.lease ? [job.lease] : []);
    for (const v of leases) {
      if (await tx.get(`village:${v}`) === job.id) await tx.delete(`village:${v}`);
    }
    if (await tx.get(`owner:${job.owner}`) === job.id) await tx.delete(`owner:${job.owner}`);
    for (const sub of job.subscribers || []) {
      if (await tx.get(`owner:${sub.owner}`) === job.id) await tx.delete(`owner:${sub.owner}`);
    }
    await tx.put('active', active.filter(id => id !== job.id));
    await tx.put('queue', queue.filter(id => id !== job.id));
    await tx.put(`job:${job.id}`, { ...job, status, lease: null, leases: [] });
  }

  async reserve(tx) {
    const active = await tx.get('active') || [];
    const queue = await tx.get('queue') || [];
    const reserved = [];
    while (queue.length && active.length < this.concurrency) {
      const id = queue.shift();
      const job = await tx.get(`job:${id}`);
      if (job?.status !== 'queued') continue;
      const next = { ...job, status: 'starting', startedAt: Date.now(), attempts: job.attempts + 1 };
      await tx.put(`job:${id}`, next);
      active.push(id);
      reserved.push(next);
    }
    await tx.put('active', active);
    await tx.put('queue', queue);
    return reserved;
  }

  async markInterrupted(job, text) {
    const ended = await this.storage.transaction(async tx => {
      const current = await tx.get(`job:${job.id}`);
      if (current?.generation !== job.generation ||
          !['starting', 'running'].includes(current.status) || current.execution !== job.execution) return null;
      const status = current.stop ? 'stopped' : 'failed';
      await this.finish(tx, current, status);
      return { ...current, status };
    });
    if (ended) await this.notify(ended, text);
  }

  async notify(job, text) {
    const controls = [[jobButton('resume', 'Resume', job.id),
      jobButton('restart', 'Start again', job.id), jobButton('new', 'New session', job.id)]];
    const message = { chat_id: job.inputs.chat_id, message_id: Number(job.inputs.status_message_id),
      parse_mode: 'HTML', text: formatCard(text), reply_markup: { inline_keyboard: controls } };
    try {
      await fetch(`https://api.telegram.org/bot${this.env.TELEGRAM_BOT_TOKEN}/editMessageText`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(message),
      });
    } catch {
      console.error('Could not notify Telegram about an interrupted cloud execution');
    }
  }

  async alarm() {
    const active = await this.storage.get('active') || [];
    await Promise.all(active.map(async id => {
      const job = await this.storage.get(`job:${id}`);
      try {
        if (job?.execution && await this.provider.completed(job.execution)) {
          await this.markInterrupted(job, 'Cloud job ended before reporting completion. Resume to recover saved work.');
        } else if (job?.status === 'starting' && Date.now() - job.startedAt > START_GRACE_MS) {
          if (job.stop || job.attempts >= 2) {
            await this.markInterrupted(job, job.stop ? 'Stopped before starting.' : 'Cloud job did not start. Check Cloud Run and tap Resume.');
          } else {
            const retry = await this.storage.transaction(async tx => {
              const current = await tx.get(`job:${id}`);
              if (current?.generation !== job.generation || current.status !== 'starting') return null;
              current.attempts++;
              current.startedAt = Date.now();
              await tx.put(`job:${id}`, current);
              return current;
            });
            if (retry) await this.launch(retry);
          }
        }
      } catch {
        // Keep the village lock when the provider cannot confirm termination.
        console.error('Could not reconcile a Cloud Run execution');
      }
    }));
    const reserved = await this.storage.transaction(tx => this.reserve(tx));
    await Promise.all(reserved.map(job => this.launch(job)));
    if ((await this.storage.get('active'))?.length || (await this.storage.get('queue'))?.length) {
      await this.schedule(ALARM_MS);
    }
  }

  async launch(job) {
    try {
      const response = await this.provider.start(job);
      if (!response.ok && response.status < 500 && response.status !== 429) {
        await this.markInterrupted(job, `Cloud Run rejected the job (HTTP ${response.status}). Check deployment and tap Resume.`);
      }
    } catch {
      // A lost response can still produce an execution. The claim fences duplicate starts.
      console.error('Cloud Run dispatch did not return a result');
    }
  }
}
