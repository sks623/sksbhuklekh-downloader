import { formatCard, jobButton } from './telegram_ui.js';

export function cloudRunEnabled(env) {
  return env.BHULEKH_BACKEND === 'cloud-run';
}

// A separate namespace keeps the existing GitHub/Drive jobs available during rollout.
function coordinator(env) {
  const binding = cloudRunEnabled(env) ? env.CLOUD_JOBS : env.JOBS;
  return binding.get(binding.idFromName(cloudRunEnabled(env) ? 'cloud-run' : 'shared-drive'));
}

export async function jobCommand(env, body) {
  const response = await coordinator(env).fetch('https://jobs.internal/command', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return response.json();
}

export async function github(env, path, body, method = 'POST') {
  const repo = `${env.GITHUB_OWNER}/${env.GITHUB_REPO}`;
  return fetch(`https://api.github.com/repos/${repo}/actions/${path}`, {
    method, headers: {
      Authorization: `Bearer ${env.GITHUB_PAT}`,
      Accept: 'application/vnd.github+json',
      'User-Agent': 'bhulekh-telegram-worker',
      'Content-Type': 'application/json',
    }, ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

async function findRun(env, job) {
  if (job.runId) {
    const response = await github(env, `runs/${job.runId}`, undefined, 'GET');
    if (!response.ok) throw new Error('Could not check GitHub run');
    return response.json();
  }
  const workflow = encodeURIComponent(env.WORKFLOW_FILE || 'scrape.yml');
  const since = new Date(job.queuedAt - 60_000).toISOString();
  const response = await github(env, `workflows/${workflow}/runs?event=workflow_dispatch&per_page=100&created=${encodeURIComponent('>=' + since)}`, undefined, 'GET');
  if (!response.ok) throw new Error('Could not look up queued GitHub run');
  const { workflow_runs: runs } = await response.json();
  return runs.find(run => run.display_title === `Bhulekh ${job.id} / ${job.generation}`);
}

export class Jobs {
  constructor(ctx, env) {
    this.storage = ctx.storage;
    this.env = env;
  }

  async dispatch(job) {
    try {
      const workflow = encodeURIComponent(this.env.WORKFLOW_FILE || 'scrape.yml');
      const response = await github(this.env, `workflows/${workflow}/dispatches`, {
        ref: this.env.GITHUB_BRANCH || 'main',
        inputs: {
          ...job.inputs,
          job_id: job.id, generation: String(job.generation),
          resume_session: job.action === 'start' ? '' : job.session || '',
          operation: job.action === 'files' || job.action === 'retry' ? job.action : 'scrape',
        },
      });
      if (response.ok) return { ok: true, continued: true, generation: job.generation };
      if (response.status >= 500) return { ok: true, uncertain: true, continued: true, generation: job.generation };
    } catch {
      // A request can succeed in GitHub even if its response is lost. The alarm reconciles it.
      return { ok: true, uncertain: true, continued: true, generation: job.generation };
    }
    await this.storage.transaction(async tx => {
      const current = await tx.get(`job:${job.id}`);
      if (current?.generation === job.generation && !current.runId) {
        current.status = 'failed';
        if (job.submittedSelectionRevision && job.action === 'start') {
          const key = `selection:${job.inputs.chat_id}`;
          const selection = await tx.get(key);
          if (selection?.revision === job.submittedSelectionRevision) {
            await tx.put(key, { villages: job.inputs.village_keys.split(','), revision: selection.revision + 1 });
          }
        }
        await tx.put(`job:${job.id}`, current);
        if (await tx.get('active') === job.id) await tx.delete('active');
      }
    });
    return { error: 'GitHub rejected the dispatch. Check the workflow and GitHub token.' };
  }

  async fetch(request) {
    const command = await request.json();
    const result = await this.storage.transaction(tx => this.update(tx, command));
    if (result.dispatch) {
      await this.storage.setAlarm(Date.now() + 45_000);
      return Response.json(await this.dispatch(result.dispatch));
    }
    if (result.force) {
      try {
        const run = await findRun(this.env, result.force);
        if (run && run.status !== 'completed') {
          const method = run.status === 'queued' ? 'cancel' : 'force-cancel';
          const response = await github(this.env, `runs/${run.id}/${method}`);
          if (!response.ok && response.status !== 409) {
            return Response.json({ error: 'GitHub rejected force stop. A normal stop is still requested.' });
          }
        }
      } catch {
        return Response.json({ error: 'Could not reach GitHub. A normal stop is still requested.' });
      }
      return Response.json({ ok: true });
    }
    return Response.json(result);
  }

  async update(tx, cmd) {
    const selectionKey = `selection:${cmd.chat}`;
    const getSelection = async () => (await tx.get(selectionKey)) || { villages: [], revision: 0 };
    if (cmd.action === 'selection') return getSelection();
    if (cmd.action === 'select') {
      const previous = await getSelection();
      if (previous.revision !== cmd.revision) return { error: 'Selection changed. Please tap again.' };
      await tx.put(selectionKey, { villages: cmd.villages, revision: previous.revision + 1 });
      return { ok: true };
    }
    const key = `job:${cmd.id}`;
    const active = await tx.get('active');
    const job = await tx.get(key);
    if (cmd.action === 'start') {
      if (active) return { error: 'A download is already queued or running for this Drive library.' };
      if (job) return { error: 'This download was already submitted.' };
      const selection = await getSelection();
      if (selection.revision !== cmd.revision || !selection.villages.length) {
        return { error: 'Selection changed. Check your villages and tap Start Download again.' };
      }
      const inputs = { ...cmd.inputs, village_keys: selection.villages.join(',') };
      await tx.put(selectionKey, { villages: [], revision: selection.revision + 1 });
      return this.enqueue(tx, { id: cmd.id, owner: cmd.owner, inputs, generation: 0,
        submittedSelectionRevision: selection.revision + 1 }, 'start');
    }
    if (!job) return { error: 'Download session not found.' };
    if (!cmd.runner) {
      if (job.owner !== cmd.owner || job.inputs.chat_id !== cmd.chat) return { error: 'This download belongs to another operator.' };
      if (cmd.action === 'new') {
        if (active === cmd.id) return { error: 'Stop this download before starting a new session.' };
        if (job.status === 'abandoned') return { error: 'A new session was already opened.' };
        const selection = await getSelection();
        await tx.put(selectionKey, { villages: [], revision: selection.revision + 1 });
        if (!['completed', 'completed_with_unresolved'].includes(job.status)) {
          job.status = 'abandoned';
          await tx.put(key, job);
        }
        return { ok: true };
      }
      if (job.status === 'abandoned') return { error: 'This queue was cleared. Choose villages for the new session.' };
      if (['stop', 'force'].includes(cmd.action)) {
        if (active !== cmd.id || (cmd.action === 'force' && cmd.generation !== job.generation)) {
          return { error: 'This run is no longer current. Use the controls on the status card.' };
        }
        job.stop = true;
        await tx.put(key, job);
        return cmd.action === 'force' ? { force: job } : { ok: true };
      }
      if (cmd.action === 'restart') {
        if (active) return { error: 'Wait for the current download to finish or stop it first.' };
        if (!['paused', 'stopped', 'failed', 'interrupted'].includes(job.status)) {
          return { error: 'Restart is available for stopped or interrupted downloads.' };
        }
        return this.enqueue(tx, { ...job, session: null, checkpointStatus: null,
          submittedSelectionRevision: null }, 'start');
      }
      if (!['resume', 'retry', 'files'].includes(cmd.action) || !job.session) return { error: 'No saved checkpoint is available yet.' };
      if (cmd.action === 'resume' && ['completed', 'completed_with_unresolved'].includes(job.status)) return { error: 'Use Get files or Retry unresolved for this completed session.' };
      if (cmd.action === 'retry' && job.status !== 'completed_with_unresolved') return { error: 'This session has no unresolved completion to retry.' };
      if (cmd.action === 'files' && !['completed', 'completed_with_unresolved'].includes(job.status)) return { error: 'Resume this session before requesting files.' };
      if (active) return { error: 'Wait for the current download to finish or stop it first.' };
      return this.enqueue(tx, job, cmd.action);
    }

    if (active !== cmd.id || job.generation !== cmd.generation ||
        (job.runId && (job.runId !== cmd.run_id || job.runAttempt !== cmd.run_attempt))) {
      return { error: 'This GitHub run no longer owns the job.' };
    }
    if (cmd.action === 'claim') {
      job.runId = cmd.run_id;
      job.runAttempt = cmd.run_attempt;
      job.status = 'running';
      await tx.put(key, job);
    } else if (!job.runId) {
      return { error: 'The GitHub run has not claimed this job.' };
    } else if (cmd.action === 'checkpoint') {
      if (!/^[a-f0-9]{32}$/.test(cmd.session_id)) return { error: 'Invalid checkpoint session ID' };
      job.session = cmd.session_id;
      job.checkpointStatus = cmd.status;
      await tx.put(key, job);
    } else if (cmd.action === 'continue') {
      if (job.stop || !job.session) return { continued: false };
      return this.enqueue(tx, job, 'resume');
    } else if (cmd.action === 'finish') {
      job.status = job.action === 'files' && cmd.status === 'stopped'
        ? job.checkpointStatus || 'completed' : cmd.status;
      await tx.put(key, job);
      await tx.delete('active');
    }
    return { stop: job.stop, ok: true };
  }

  async enqueue(tx, job, action) {
    Object.assign(job, { action, generation: job.generation + 1, status: 'queued', stop: false,
      runId: null, runAttempt: null, queuedAt: Date.now() });
    await tx.put(`job:${job.id}`, job);
    await tx.put('active', job.id);
    return { dispatch: job };
  }

  async alarm() {
    const id = await this.storage.get('active');
    if (!id) return;
    const key = `job:${id}`;
    const job = await this.storage.get(key);
    let expired = false;
    try {
      const run = await findRun(this.env, job);
      expired = run ? run.status === 'completed' : Date.now() - job.queuedAt > 30 * 60_000;
    } catch {
      // Keep ownership if GitHub cannot confirm the run ended.
    }
    if (expired) {
      const ended = await this.storage.transaction(async tx => {
        const current = await tx.get(key);
        if (await tx.get('active') !== id || current.generation !== job.generation) return null;
        const completed = ['completed', 'completed_with_unresolved'].includes(current.checkpointStatus);
        current.status = completed ? current.checkpointStatus : current.stop ? 'stopped' : 'interrupted';
        await tx.put(key, current);
        await tx.delete('active');
        return current;
      });
      if (ended && ended.inputs.status_message_id) {
        const completed = ['completed', 'completed_with_unresolved'].includes(ended.status);
        const buttons = [];
        if (completed) buttons.push(jobButton('files', 'Get files', id));
        if (ended.status === 'completed_with_unresolved') buttons.push(jobButton('retry', 'Retry unresolved', id));
        if (!completed && ended.session) buttons.push(jobButton('resume', 'Resume', id));
        if (!completed) buttons.push(jobButton('restart', 'Start again', id));
        buttons.push(jobButton('new', 'New session', id));
        const reply_markup = { inline_keyboard: [buttons] };
        const text = completed
          ? '📁 Bhulekh · Checkpoint saved\nFile delivery was interrupted. Tap Get files to try again.'
          : `⏸ Bhulekh · ${ended.status === 'stopped' ? 'Stopped' : 'GitHub job interrupted'}\n${ended.session
            ? 'Resume from the last confirmed Drive checkpoint.'
            : 'No checkpoint was confirmed. Start again or choose a new session.'}`;
        await fetch(`https://api.telegram.org/bot${this.env.TELEGRAM_BOT_TOKEN}/editMessageText`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ chat_id: ended.inputs.chat_id,
            message_id: Number(ended.inputs.status_message_id), reply_markup,
            parse_mode: 'HTML', text: formatCard(text),
          }),
        });
      }
    }
    if (await this.storage.get('active')) await this.storage.setAlarm(Date.now() + 45_000);
  }
}
