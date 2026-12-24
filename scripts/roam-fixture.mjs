// Disposable protocol double. No Roam imports, network, or credential/config access.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { appendFileSync } from 'node:fs';
import { basename, isAbsolute, join } from 'node:path';
import { createInterface } from 'node:readline';
import { setTimeout as sleep } from 'node:timers/promises';

const home = process.env.HOME;
assert(home && isAbsolute(home) && /^\.marrow-roam-\.blood-tmp-\d+-\d+$/.test(basename(home)));
for (const variable of ['XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_DATA_HOME', 'TMPDIR']) {
  assert(process.env[variable]?.startsWith(`${home}/`));
}
assert(!process.env.MARROW_ROAM_BRIDGE && !process.env.NODE_OPTIONS);
const scenario = process.env.MARROW_FAKE_SCENARIO;
const person = process.env.MARROW_FAKE_PERSON;
const mode = process.argv[2];
const log = (value) => appendFileSync(join(home, 'actions'), `${JSON.stringify(value)}\n`);
const line = (event) => `${JSON.stringify(event)}\n`;
async function write(bytes) {
  if (!process.stdout.write(bytes)) await once(process.stdout, 'drain');
}
const emit = (event) => write(line(event));

if (mode === 'list') {
  if (scenario === 'quiet') {
    await sleep(60_000);
  } else if (scenario === 'error') {
    await emit({ type: 'error', message: '\u001b[0mfixture\nerror' });
  } else if (scenario === 'malformed') {
    await write('{invalid}\n');
  } else if (scenario === 'invalid-utf8') {
    await write(Buffer.from([123, 34, 120, 34, 58, 34, 0xff, 34, 125, 10]));
  } else if (scenario === 'partial') {
    await write('{"type":"sessions"');
  } else if (scenario === 'oversize') {
    // Stream an unterminated record, respecting pipe backpressure.
    const chunk = Buffer.alloc(65536, 0x20);
    for (let i = 0; i <= 256; i++) await write(chunk);
  } else {
    await emit({ type: 'sessions', sessions: [{ id: 'ticket', name: 'Test 🧪', directory: home }] });
  }
} else {
  assert.equal(mode, 'attach');
  const lines = createInterface({ input: process.stdin, terminal: false });
  let current;
  let lastId = 0;
  let newCount = 0;
  const agent = (key, name, main, local, status) => ({ key, name, main, local, status });
  const roster = [agent('main', 'main', true, true, 'running'), agent('review', 'same name', false, true, 'idle'),
    agent('refuse', 'same name', false, true, 'idle'), agent('remote', 'remote', false, false, 'running')];
  function view(busy) {
    return { type: 'view', busy, messages: [{ role: 'assistant', content: [{ type: 'text', text: `Read 🙂 from ${current.key}` }] }],
      steering: busy ? ['queue steer'] : [], followUp: busy ? ['queue follow-up'] : [],
      stats: { tokens: { input: 5, total: 7 }, cost: 0.02 } };
  }
  async function attach(id, directory, key) {
    const previous = current;
    current = { id, directory, key };
    const encoded = scenario === 'wrong-identity' ? [person, id, 'wrong'] : [person, id, key];
    await write(line({ type: 'attached', id, directory, name: 'Fixture ticket', conversation: key,
      agentName: key === 'main' ? null : 'same name', key: JSON.stringify(encoded), fresh: !!previous }) +
      (previous?.id !== id ? line({ type: 'agents', agents: roster }) : ''));
    if (scenario === 'missing-view') return;
    const bytes = Buffer.from(line(view(!previous && scenario !== 'idle')));
    const start = bytes.indexOf(Buffer.from('🙂'));
    await write(bytes.subarray(0, start + 2));
    await sleep(35);
    await write(Buffer.concat([bytes.subarray(start + 2), Buffer.from(line({ type: 'state',
      model: { provider: 'fixture', id: 'demo' }, thinking: 'low' }))]));
  }
  for await (const input of lines) {
    const action = JSON.parse(input);
    log(action);
    if (!current) {
      assert.deepEqual(Object.keys(action).sort(), ['directory', 'session', 'type', 'version']);
      assert.equal(action.type, 'open');
      assert.equal(action.version, 1);
      assert(action.directory.startsWith(home));
      if (scenario === 'view-first') { current = { key: 'main' }; await emit(view(true)); continue; }
      await attach(scenario === 'wrong-session' ? 'unexpected' : action.session ?? 'ticket', join(action.directory, 'checkout'), 'main');
      continue;
    }
    if (action.type === 'send') {
      assert.deepEqual(Object.keys(action).sort(), ['id', 'text', 'type', 'whenBusy']);
      assert(Number.isSafeInteger(action.id) && action.id > lastId);
      assert(['steer', 'followUp'].includes(action.whenBusy));
      lastId = action.id;
      if (scenario === 'disconnect') process.exit(0);
      if (scenario === 'quiet-send') { await emit(view(true)); continue; }
      await write(line({ type: 'result', action: 'send', id: action.id + 100 }) + line(view(false)));
      const error = action.text.includes('refuse') ? 'not\nconfirmed' : undefined;
      await emit({ type: 'result', action: 'send', id: action.id, error });
    } else if (action.type === 'abort') {
      assert.deepEqual(Object.keys(action).sort(), ['id', 'type']);
      assert(Number.isSafeInteger(action.id) && action.id > lastId);
      lastId = action.id;
      await write(line({ type: 'result', action: 'abort', id: action.id + 100 }) +
        line({ type: 'result', action: 'abort', id: action.id }) + line(view(false)));
    } else if (action.type === 'select') {
      assert.deepEqual(Object.keys(action).sort(), ['key', 'type']);
      if (action.key === 'refuse') {
        await emit({ type: 'result', action: 'select', error: 'Select refused' });
      } else {
        assert(['review', 'main'].includes(action.key));
        await emit(view(true)); // old attachment remains readable until commit
        await attach(current.id, current.directory, action.key);
      }
    } else if (action.type === 'new') {
      assert.deepEqual(action, { type: 'new' });
      await attach(`new-${++newCount}`, current.directory, 'main');
    } else {
      assert.fail(`unexpected ${action.type}`);
    }
  }
}
