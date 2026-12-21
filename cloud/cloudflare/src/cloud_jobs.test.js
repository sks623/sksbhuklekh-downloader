import test from 'node:test';
import assert from 'node:assert/strict';
import { CloudJobs } from './cloud_jobs.js';

function fixture() {
  const entries = new Map();
  const storage = {
    get: key => structuredClone(entries.get(key)),
    put: (key, value) => entries.set(key, structuredClone(value)),
    delete: key => entries.delete(key),
    transaction: fn => fn(storage),
    getAlarm: () => null,
    setAlarm: () => {},
  };
  const cloud = new CloudJobs({ storage }, { CLOUD_RUN_CONCURRENT_JOBS: '2' });
  const launched = [];
  cloud.provider = {
    start: async job => { launched.push(job.id); return new Response(null, { status: 200 }); },
    completed: async () => false,
  };
  cloud.notify = async () => {};
  const action = cmd => cloud.update(storage, cmd);
  const submit = async (id, chat, villages) => {
    const previous = await action({ action: 'selection', chat });
    await action({ action: 'select', chat, villages, revision: previous.revision });
    return action({ action: 'start', id, owner: chat, chat, revision: previous.revision + 1,
      inputs: { chat_id: chat, workers: '10', export_mode: 'per_village' } });
  };
  return { action, submit, cloud, launched };
}

const runner = (id, suffix = id) => ({ id, generation: 1, runner: true, execution: `bhulekh-${suffix}` });

test('two private users run at once and a third is automatically started when a slot opens', async () => {
  const { action, submit, cloud, launched } = fixture();
  assert.ok((await submit('a', '11', ['6/3/502'])).ok);
  assert.ok((await submit('b', '22', ['6/3/503'])).ok);
  assert.ok((await submit('c', '33', ['6/3/502'])).ok);
  assert.match((await submit('d', '11', ['6/3/503'])).error, /already have/);
  await cloud.alarm();
  assert.deepEqual(launched, ['a', 'b']);
  for (const [id, village] of [['a', '6/3/502'], ['b', '6/3/503']]) {
    assert.ok((await action({ ...runner(id), action: 'claim' })).ok);
    assert.equal((await action({ ...runner(id), action: 'acquire', village })).acquired, true);
  }
  assert.match((await action({ id: 'a', owner: '22', chat: '22', action: 'stop' })).error, /another operator/);
  await action({ ...runner('a'), action: 'finish', status: 'completed' });
  await cloud.alarm();
  assert.deepEqual(launched, ['a', 'b', 'c']);
});

test('overlapping village work waits for publication and duplicate execution cannot release the lock', async () => {
  const { action, submit, cloud } = fixture();
  const village = '6/3/502';
  await submit('a', '11', [village]);
  await submit('b', '22', [village]);
  await cloud.alarm();
  await action({ ...runner('a'), action: 'claim' });
  await action({ ...runner('b'), action: 'claim' });
  assert.equal((await action({ ...runner('a'), action: 'acquire', village })).acquired, true);
  assert.equal((await action({ ...runner('b'), action: 'acquire', village })).acquired, false);
  assert.ok((await action({ ...runner('a', 'duplicate'), action: 'claim' })).error);
  assert.ok((await action({ ...runner('a', 'duplicate'), action: 'release', village })).error);
  await action({ ...runner('a'), action: 'checkpoint', village, status: 'completed', session_id: 'a'.repeat(32) });
  await action({ ...runner('a'), action: 'release', village });
  assert.equal((await action({ ...runner('b'), action: 'acquire', village })).acquired, true);
});

test('stopping keeps the village locked until its execution settles', async () => {
  const { action, submit, cloud, launched } = fixture();
  const village = '6/3/502';
  await submit('a', '11', [village]);
  await submit('b', '22', [village]);
  await submit('c', '33', [village]);
  await action({ id: 'c', owner: '33', chat: '33', action: 'stop' });
  await cloud.alarm();
  await action({ ...runner('a'), action: 'claim' });
  await action({ ...runner('b'), action: 'claim' });
  await action({ ...runner('a'), action: 'acquire', village });
  await action({ id: 'a', owner: '11', chat: '11', action: 'stop' });
  assert.equal((await action({ ...runner('a'), action: 'poll' })).stop, true);
  assert.equal((await action({ ...runner('b'), action: 'acquire', village })).acquired, false);
  await action({ ...runner('a'), action: 'finish', status: 'stopped' });
  assert.equal((await action({ ...runner('b'), action: 'acquire', village })).acquired, true);
  await cloud.alarm();
  assert.deepEqual(launched, ['a', 'b']);
});

test('Cloud Run dispatch signs its token request and passes only the job ID and generation', async t => {
  const { CloudRun } = await import('./cloud_run.js');
  const pair = await crypto.subtle.generateKey(
    { name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: Uint8Array.of(1, 0, 1), hash: 'SHA-256' },
    true, ['sign', 'verify'],
  );
  const bytes = new Uint8Array(await crypto.subtle.exportKey('pkcs8', pair.privateKey));
  const pem = `-----BEGIN PRIVATE KEY-----\n${Buffer.from(bytes).toString('base64')}\n-----END PRIVATE KEY-----`;
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push({ url, ...options });
    if (url.endsWith('/token')) {
      const [header, claims, signature] = options.body.get('assertion').split('.');
      assert.equal(JSON.parse(Buffer.from(claims, 'base64url')).aud, url);
      assert.equal(await crypto.subtle.verify('RSASSA-PKCS1-v1_5', pair.publicKey,
        Buffer.from(signature, 'base64url'), Buffer.from(`${header}.${claims}`)), true);
      return Response.json({ access_token: 'fixture', expires_in: 3600 });
    }
    return Response.json({});
  });
  const run = new CloudRun({ CLOUD_RUN_PROJECT: 'fixture', CLOUD_RUN_REGION: 'asia-south1',
    CLOUD_RUN_JOB: 'bhulekh-download',
    CLOUD_RUN_DISPATCHER_KEY: JSON.stringify({ client_email: 'TEST', private_key: pem }) });
  await run.start({ id: 'a'.repeat(32), generation: 2, inputs: { chat_id: 'private' } });
  assert.equal(requests[1].url, 'https://run.googleapis.com/v2/projects/fixture/locations/asia-south1/jobs/bhulekh-download:run');
  assert.equal(requests[1].headers.Authorization, 'Bearer fixture');
  assert.deepEqual(JSON.parse(requests[1].body).overrides.containerOverrides[0].env, [
    { name: 'BHULEKH_JOB_ID', value: 'a'.repeat(32) },
    { name: 'BHULEKH_GENERATION', value: '2' },
  ]);
});

test('second user requesting an active village attaches as subscriber without launching a duplicate job', async () => {
  const { action, submit, cloud, launched } = fixture();
  const village = '6/3/502';
  assert.ok((await submit('a', '11', [village])).ok);
  await cloud.alarm();
  await action({ ...runner('a'), action: 'claim' });
  const second = await submit('b', '22', [village]);
  assert.equal(second.attached, true);
  assert.equal(second.job_id, 'a');
  assert.match(second.message, /Downloading is in progress/);
  await cloud.alarm();
  assert.deepEqual(launched, ['a']);
  const poll = await action({ ...runner('a'), action: 'poll' });
  assert.equal(poll.subscribers.length, 1);
  assert.equal(poll.subscribers[0].chat_id, '22');
  // Unsubscribing user B must not stop user A's job.
  const unsub = await action({ id: 'a', owner: '22', chat: '22', action: 'stop' });
  assert.equal(unsub.unsubscribed, true);
  assert.equal((await action({ ...runner('a'), action: 'poll' })).stop, false);
  assert.equal((await action({ ...runner('a'), action: 'poll' })).subscribers.length, 0);
});
