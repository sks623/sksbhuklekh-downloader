import assert from 'node:assert/strict';
import test from 'node:test';
import { Jobs } from './jobs.js';
import { searchVillagesInTahasil } from './worker.js';

function fixture() {
  const records = new Map();
  const tx = {
    async get(key) { return structuredClone(records.get(key)); },
    async put(key, value) { records.set(key, structuredClone(value)); },
    async delete(key) { records.delete(key); },
  };
  const jobs = new Jobs({ storage: tx }, {});
  return body => jobs.update(tx, body);
}

test('a stop while queued prevents a runner from scraping or dispatching a successor', async () => {
  const command = fixture();
  const first = { id: 'a', owner: '1', chat: '1', revision: 1, inputs: { chat_id: '1' } };
  await command({ action: 'select', chat: '1', revision: 0, villages: ['6/3/503'] });
  const runner = { id: 'a', generation: 1, runner: true, run_id: '44', run_attempt: '1' };
  assert.ok((await command({ ...first, action: 'start' })).dispatch);
  assert.ok((await command({ ...first, id: 'b', action: 'start' })).error);
  assert.ok((await command({ id: 'a', owner: '2', chat: '1', action: 'stop' })).error);
  assert.ok((await command({ id: 'a', owner: '1', chat: '1', action: 'stop' })).ok);
  assert.equal((await command({ ...runner, action: 'claim' })).stop, true);
  assert.equal((await command({ ...runner, action: 'continue' })).continued, false);
  assert.ok((await command({ ...runner, action: 'finish', status: 'stopped' })).ok);
  const selection = await command({ action: 'selection', chat: '1' });
  assert.deepEqual(selection.villages, []);
  await command({ action: 'select', chat: '1', revision: selection.revision, villages: ['6/3/504'] });
  const second = await command({ ...first, id: 'b', revision: selection.revision + 1, action: 'start' });
  assert.equal(second.dispatch.inputs.village_keys, '6/3/504');
});

test('a GitHub rollover retains session ownership and rejects stale runners and confirmations', async () => {
  const command = fixture();
  const session = 'a'.repeat(32);
  const owner = { id: 'a', owner: '1', chat: '1' };
  const runner = { id: 'a', generation: 1, runner: true, run_id: '44', run_attempt: '1' };
  await command({ action: 'select', chat: '1', revision: 0, villages: ['6/3/503'] });
  await command({ ...owner, action: 'start', revision: 1, inputs: { chat_id: '1' } });
  await command({ ...runner, action: 'claim' });
  await command({ ...runner, action: 'checkpoint', session_id: session });
  const { dispatch } = await command({ ...runner, action: 'continue' });
  assert.equal(dispatch.generation, 2);
  assert.equal(dispatch.session, session);
  assert.equal(dispatch.action, 'resume');
  assert.ok((await command({ ...runner, action: 'continue' })).error);
  assert.ok((await command({ ...owner, action: 'force', generation: 1 })).error);
  assert.ok((await command({ ...runner, generation: 2, run_id: '45', action: 'claim' })).ok);
});

test('resume keeps the checkpoint, restart reuses villages, and new session clears only queues', async () => {
  const command = fixture();
  const session = 'a'.repeat(32);
  const owner = { id: 'a', owner: '1', chat: '1' };
  const runner = { id: 'a', generation: 1, runner: true, run_id: '44', run_attempt: '1' };
  await command({ action: 'select', chat: '1', revision: 0, villages: ['6/3/503'] });
  await command({ ...owner, action: 'start', revision: 1, inputs: { chat_id: '1' } });
  await command({ ...runner, action: 'claim' });
  await command({ ...runner, action: 'checkpoint', session_id: session, status: 'stopped' });
  await command({ ...runner, action: 'finish', status: 'stopped' });
  const resume = await command({ ...owner, action: 'resume' });
  assert.equal(resume.dispatch.session, session);
  const resumed = { ...runner, generation: 2, run_id: '45' };
  await command({ ...resumed, action: 'claim' });
  await command({ ...resumed, action: 'finish', status: 'stopped' });
  const restart = await command({ ...owner, action: 'restart' });
  assert.equal(restart.dispatch.session, null);
  assert.equal(restart.dispatch.inputs.village_keys, '6/3/503');
  assert.ok((await command({ ...owner, action: 'new' })).error);
  const restarted = { ...runner, generation: 3, run_id: '46' };
  await command({ ...restarted, action: 'claim' });
  await command({ ...restarted, action: 'checkpoint', session_id: session, status: 'stopped' });
  await command({ ...restarted, action: 'finish', status: 'stopped' });
  const selection = await command({ action: 'selection', chat: '1' });
  await command({ action: 'select', chat: '1', revision: selection.revision, villages: ['6/3/504'] });
  assert.ok((await command({ ...owner, action: 'new' })).ok);
  assert.deepEqual((await command({ action: 'selection', chat: '1' })).villages, []);
  assert.ok((await command({ ...owner, action: 'resume' })).error);
});

test('Telegram clears stale village selections and shows actionable buttons in the chat', async t => {
  const { default: worker } = await import('./worker.js');
  const kv = new Map([['chat:11', JSON.stringify({ selected: ['6/3/503'], workers: 7 })]]);
  const commands = new Map();
  const telegram = [];
  const dispatches = [];
  const env = {
    TELEGRAM_ALLOWED_CHAT_IDS: '11', TELEGRAM_WEBHOOK_SECRET: 'webhook',
    TELEGRAM_BOT_TOKEN: 'local-test', GITHUB_OWNER: 'local', GITHUB_REPO: 'test',
    BOT_STATE: { get: key => kv.get(key), put: (key, value) => kv.set(key, value) },
  };
  const storage = {
    get: key => structuredClone(commands.get(key)),
    put: (key, value) => commands.set(key, structuredClone(value)),
    delete: key => commands.delete(key),
    setAlarm() {},
    transaction(fn) { return fn(this); },
  };
  const jobs = new Jobs({ storage }, env);
  env.JOBS = { idFromName: value => value, get: () => ({
    fetch: (url, options) => jobs.fetch(new Request(url, options)),
  }) };
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const body = JSON.parse(options.body || '{}');
    if (url.startsWith('https://api.telegram.org/')) {
      telegram.push({ method: url.split('/').at(-1), ...body });
      return Response.json({ ok: true, result: { message_id: 101 } });
    }
    if (url.endsWith('/dispatches')) {
      dispatches.push(body);
      return new Response(null, { status: 204 });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });
  const callback = async (data, userId = 11, chat = { id: userId, type: 'private' }) => {
    const res = await worker.fetch(new Request('https://worker.local/webhook', {
      method: 'POST', headers: { 'X-Telegram-Bot-Api-Secret-Token': 'webhook' },
      body: JSON.stringify({ callback_query: { id: 'callback', from: { id: userId },
        message: { chat, message_id: 100 }, data } }),
    }), env);
    assert.equal(res.status, 200);
  };
  await callback('v:6/3/502');
  await callback('go');
  const input = dispatches[0].inputs;
  assert.equal(input.village_keys, '6/3/502');
  assert.equal(input.workers, '10');
  const card = telegram.find(event => event.method === 'sendMessage' && event.text.startsWith('<b>⏳ Bhulekh · Queued'));
  assert.deepEqual(card.reply_markup.inline_keyboard[0].map(button => button.text), ['Stop', 'Force stop']);
  assert.deepEqual(card.reply_markup.inline_keyboard[0].map(button => button.style), ['danger', 'danger']);
  assert.equal(card.parse_mode, 'HTML');
  assert.match(telegram.at(-1).text, /Selected: 0 village/);
  await callback(card.reply_markup.inline_keyboard[0][0].callback_data);
  assert.equal(commands.get(`job:${input.job_id}`).stop, true);

  // The shortcut should open the picker even when a village search is active.
  await callback('srch:6/3');
  const response = await worker.fetch(new Request('https://worker.local/webhook', {
    method: 'POST', headers: { 'X-Telegram-Bot-Api-Secret-Token': 'webhook' },
    body: JSON.stringify({ message: { chat: { id: 11 }, text: ' sKs ' } }),
  }), env);
  assert.equal(response.status, 200);
  assert.match(telegram.at(-1).text, /Select a District/);
  assert.equal(dispatches.length, 1);

  await callback('v:6/3/504', 22);
  assert.match(telegram.at(-1).text, /restricted/);

  env.TELEGRAM_PUBLIC_ACCESS = 'true';
  await callback('v:6/3/504', 22);
  assert.match(telegram.at(-1).text, /Selected: 1 village/);
  await callback(card.reply_markup.inline_keyboard[0][0].callback_data, 22);
  assert.match(telegram.at(-1).text, /belongs to another operator/);
  await callback('go', 22);
  assert.match(telegram.at(-2).text, /already queued or running/);
  assert.equal(dispatches.length, 1);

  const runner = { runner: true, id: input.job_id, generation: 1, run_id: '44', run_attempt: '1' };
  await jobs.update(storage, { ...runner, action: 'claim' });
  await jobs.update(storage, { ...runner, action: 'finish', status: 'stopped' });
  await callback('go', 22, { id: -50, type: 'supergroup' });
  assert.match(telegram.at(-1).text, /private chat/);
  await callback('go', 22);
  assert.equal(dispatches[1].inputs.village_keys, '6/3/504');
  assert.equal(dispatches[1].inputs.chat_id, '22');

  const unsigned = await worker.fetch(new Request('https://worker.local/webhook', { method: 'POST' }), env);
  assert.equal(unsigned.status, 401);
});

test('comma-separated village search returns deduplicated matches across terms and supports Select Matches', () => {
  const hits = searchVillagesInTahasil('6', '3', '503, 502, 503, Medinipur');
  const codes = hits.map(r => String(r[0]));
  assert.equal(codes[0], '503');
  assert.equal(codes[1], '502');
  assert.equal(codes.filter(c => c === '503').length, 1);
  assert.ok(codes.includes('160'));
});
