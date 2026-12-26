import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, realpath, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import test from 'node:test';
import { BACKGROUND_CONTEXT as context, PI_WORKSPACE, Workspace } from '@earendil-works/pi-roam/v1';
import { MySignIns } from '@earendil-works/pi-roam/v1/sign-in';
import { callAnswer, owner, TEST_MODEL_PROVIDER, testModelProvider, testServer } from '@earendil-works/pi-roam/v1/testing';
import { redeemLink } from './login.mjs';

// Exercise the real device-link exchange, replacing only the interactive paste.
async function signIn(server, person) {
  const page = await server.client(person, context);
  const origin = `http://localhost:${server.port}`;
  const { url, workspace } = await page.root(async ctx => {
    const mine = await ctx.get(MySignIns, {});
    const root = await ctx.get(Workspace, { workspace: PI_WORKSPACE });
    const { url } = await mine.linkDevice({ origin }, ctx);
    return { url, workspace: root.info.value.workspace };
  }, context);
  assert.equal(new URL(url).origin, origin);
  const device = await redeemLink(url);
  const folder = join(server.home, 'marrow/roam');
  await mkdir(folder, { recursive: true, mode: 0o700 });
  await writeFile(join(folder, 'device.json'), JSON.stringify(device), { mode: 0o600 });
  return workspace;
}

function bridge(t, home, ...args) {
  const child = spawn(process.execPath, ['bridge.mjs', ...args], {
    cwd: import.meta.dirname, stdio: ['pipe', 'pipe', 'inherit'],
    env: { HOME: home, XDG_STATE_HOME: home, PATH: process.env.PATH },
  });
  t.after(() => child.kill());
  const closed = once(child, 'close');
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let agents, reviews;
  return {
    // The roster and transcript are separate watches; neither orders the other.
    async roster(accept) {
      if (agents && accept(agents)) return agents;
      return (await this.read('agents', event => accept(event.agents))).agents;
    },
    async reviews(accept) {
      if (reviews && accept(reviews)) return reviews;
      return this.read('reviews', accept);
    },
    send(action) { child.stdin.write(JSON.stringify(action) + '\n'); },
    async read(type, accept = () => true, expectError = false) {
      for (;;) {
        const { value, done } = await lines.next();
        assert.ok(!done, `Bridge closed before ${type}`);
        const event = JSON.parse(value);
        if (event.type === 'agents') agents = event.agents;
        if (event.type === 'reviews') reviews = event;
        const matches = event.type === type && accept(event);
        if (event.type === 'error' || (event.error && !(matches && expectError))) {
          assert.fail(event.error ?? event.message);
        }
        if (matches) return event;
      }
    },
    async close() {
      child.stdin.end();
      assert.deepEqual(await closed, [0, null]);
    },
  };
}

test('bridge creates, chats, lists and reopens across processes', { timeout: 120_000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const by = await owner(server, context);
  const workspace = await signIn(server, by);
  const provider = await testModelProvider(server, { workspace, by, script: ['HELLO_ROAM', 'MARROW_RECEIVED: `result.txt:2:1`'] }, context);
  const directory = join(server.home, 'checkout');
  await mkdir(directory);

  const first = bridge(t, server.home);
  first.send({ type: 'open', version: 1, session: null, directory });
  const attached = await first.read('attached');
  assert.equal(attached.directory, directory);
  first.send({ type: 'setModel', provider, model: 'faux-1' });
  await first.read('state', event => event.action === 'setModel');
  first.send({ type: 'send', id: 1, text: 'Hi', whenBusy: 'followUp' });
  assert.equal((await first.read('result')).id, 1);
  const reply = await first.read('view', event => !event.busy && event.messages.at(-1)?.role === 'assistant');
  assert.deepEqual(reply.messages.map(m => m.content[0]?.text), ['Hi', 'HELLO_ROAM']);
  await first.close();

  const picker = bridge(t, server.home, 'list');
  const { sessions } = await picker.read('sessions');
  assert.deepEqual(sessions.map(s => [s.id, s.directory]), [[attached.id, directory]]);
  await picker.close();

  const next = bridge(t, server.home);
  next.send({ type: 'open', version: 1, session: attached.id, directory: server.home });
  const reopened = await next.read('attached');
  assert.equal(reopened.key, attached.key);
  assert.equal(reopened.directory, directory);
  assert.deepEqual((await next.read('view')).messages, reply.messages);
  await next.close();

  await editorTest(t, server, directory, attached.id);
});

// Optional: run the Blood editor itself in a controlling terminal.
async function editorTest(t, server, directory, session, ...args) {
  if (!process.env.MARROW_BINARY) return;
  const editor = spawn('python3', [join(import.meta.dirname, '../scripts/roam-pty.py'),
    process.env.MARROW_BINARY, directory, session, ...args], {
    stdio: 'inherit', env: { HOME: server.home, PATH: process.env.PATH,
      MARROW_ROAM_BRIDGE: join(import.meta.dirname, 'bridge.mjs') },
  });
  t.after(() => editor.kill());
  assert.deepEqual(await once(editor, 'close'), [0, null]);
}

test('bridge switches to a subagent, sends directly and returns to main', { timeout: 120_000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const by = await owner(server, context);
  const workspace = await signIn(server, by);
  // Each conversation starts at script index zero. Give the child its own
  // provider so it answers the task rather than trying to spawn another child.
  const reviewer = await testModelProvider(server, {
    workspace, by, name: 'Reviewer', script: ['CHILD_DONE', 'CHILD_FOLLOWUP'],
  }, context);
  const model = { provider: reviewer, model: 'faux-1', thinking: 'off' };
  // The one-shot is archived before the reviewer starts and must not be selectable.
  const code = `
    const model = ${JSON.stringify(model)};
    await tools.pi__subagents__tools__spawn({ name: 'temporary', task: 'Check', model, once: true });
    return await tools.pi__subagents__tools__spawn({ name: 'reviewer', task: 'Review this', model, wait: true });
  `;
  const provider = await testModelProvider(server, {
    workspace, by, name: 'Main', script: [callAnswer('codemode', { code }), 'MAIN_DONE'],
  }, context);
  const directory = join(server.home, 'checkout');
  await mkdir(directory);
  const client = bridge(t, server.home);
  client.send({ type: 'open', version: 1, session: null, directory });
  const opened = await client.read('attached');
  client.send({ type: 'setModel', provider, model: 'faux-1' });
  await client.read('state', event => event.action === 'setModel');
  client.send({ type: 'send', id: 1, text: 'Start a review', whenBusy: 'followUp' });
  const settled = event => !event.busy && event.messages.at(-1)?.role === 'assistant';
  const original = await client.read('view', settled);
  const result = original.messages.find(m => m.role === 'toolResult');
  assert.match(result.content.map(p => p.text).join(''), /CHILD_DONE/);
  assert.equal(original.messages.at(-1).content[0].text, 'MAIN_DONE');
  const agents = await client.roster(rows => rows.some(row => row.name === 'reviewer')
    && rows.every(row => row.status === 'Idle'));
  const [main, child] = agents;
  assert.deepEqual(agents.map(a => [a.name, a.main, a.local]), [['main', true, true], ['reviewer', false, true]]);
  assert.equal(opened.conversation, main.key);
  assert.notEqual(main.key, child.key);

  client.send({ type: 'select', key: child.key });
  const attached = await client.read('attached');
  assert.equal(attached.id, opened.id);
  assert.equal(attached.agentName, 'reviewer');
  assert.equal(attached.conversation, child.key);
  assert.notEqual(attached.key, opened.key);
  const texts = view => view.messages.map(m => m.content[0]?.text);
  assert.deepEqual(texts(await client.read('view')), ['Review this', 'CHILD_DONE']);
  client.send({ type: 'select', key: 'missing' });
  const refusal = await client.read('result', event => event.action === 'select', true);
  assert.match(refusal.error, /Unknown or archived/);
  // Refusing a switch must leave the reviewer attached for the next send.
  client.send({ type: 'send', id: 2, text: 'Check again', whenBusy: 'followUp' });
  const reply = await client.read('view', event => settled(event) && event.messages.length > 2);
  assert.deepEqual(texts(reply), ['Review this', 'CHILD_DONE', 'Check again', 'CHILD_FOLLOWUP']);

  client.send({ type: 'select', key: main.key });
  const returned = await client.read('attached');
  assert.equal(returned.agentName, null);
  assert.equal(returned.key, opened.key);
  assert.deepEqual((await client.read('view')).messages, original.messages);
  await client.close();
  await editorTest(t, server, directory, opened.id, 'agents');
});

async function reviewCheckout(home) {
  const directory = join(await realpath(home), 'checkout');
  await mkdir(directory);
  const git = (...args) => execFileSync('git', args, {
    cwd: directory, env: { HOME: home, PATH: process.env.PATH, GIT_CONFIG_NOSYSTEM: '1' },
  });
  git('init', '-q', '-b', 'main');
  const file = join(directory, 'review.txt');
  await writeFile(file, 'first line\noriginal line\nlast line\n');
  git('add', 'review.txt');
  git('-c', 'user.name=Tester', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'Baseline');
  await writeFile(file, 'first line\nchanged line\nlast line\n');
  return directory;
}

test('bridge follows a reviewer comment, drafts a reply, resolves and reopens', { timeout: 120_000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const by = await owner(server, context);
  const workspace = await signIn(server, by);
  const directory = await reviewCheckout(server.home);
  const reviewer = await testModelProvider(server, {
    workspace, by, name: 'Reviewer', script: [callAnswer('codemode', {
      code: `return await tools.pi__vcs__tools__comment({ path: 'review.txt', line: 2, body: 'REVIEW_NOTE' })`,
    }), 'COMMENT_DONE'],
  }, context);
  const task = { name: 'reviewer', task: 'Review the change', wait: true,
    model: { provider: reviewer, model: 'faux-1', thinking: 'off' } };
  const code = `return await tools.pi__subagents__tools__spawn(${JSON.stringify(task)})`;
  const provider = await testModelProvider(server, {
    workspace, by, name: 'Main', script: [callAnswer('codemode', { code }), 'REVIEW_DONE'],
  }, context);
  const client = bridge(t, server.home);
  client.send({ type: 'open', version: 1, session: null, directory });
  const { id: session } = await client.read('attached');
  client.send({ type: 'setModel', provider, model: 'faux-1' });
  await client.read('state', event => event.action === 'setModel');
  client.send({ type: 'review' });
  assert.deepEqual((await client.read('reviews')).threads, []);
  client.send({ type: 'send', id: 1, text: 'Start a review', whenBusy: 'followUp' });
  const view = await client.read('view', event => !event.busy && event.messages.at(-1)?.role === 'assistant');
  assert.equal(view.messages.at(-1).content[0].text, 'REVIEW_DONE');
  const update = await client.reviews(event => event.threads.length > 0);
  assert.equal(update.session, session);
  assert.equal(update.repository, directory);
  assert.equal(update.threads.length, 1);
  const [thread] = update.threads;
  const comment = thread.id;
  assert.ok(comment);
  assert.deepEqual(thread, {
    id: comment, root: directory, path: 'review.txt', side: 'new', line: 2, endLine: 2,
    quote: 'changed line', body: 'Agent: REVIEW_NOTE', resolved: false, local: true, draft: false,
  });
  client.send({ type: 'review' });
  assert.deepEqual(await client.read('reviews'), update);

  // A watch update can arrive on either side of the command acknowledgement.
  client.send({ type: 'reviewReply', id: 2, comment, body: 'REVIEW_DRAFT' });
  assert.equal((await client.read('result', event => event.id === 2)).action, 'reviewReply');
  const drafted = await client.reviews(event => event.threads[0]?.body.includes('REVIEW_DRAFT'));
  assert.equal(drafted.threads[0].draft, false);
  assert.match(drafted.threads[0].body, /Agent: REVIEW_NOTE\s+You \(draft\): REVIEW_DRAFT/);
  await editorTest(t, server, directory, session, 'reviews');
  if (process.env.MARROW_BINARY) {
    // Observe the editor's draft from a separate signed-in client.
    const reply = await client.reviews(event => event.threads[0]?.body.includes('MARROW_DRAFT'));
    assert.match(reply.threads[0].body, /You \(draft\): MARROW_DRAFT/);
    assert.match(reply.threads[0].body, /You \(draft\): REVIEW_DRAFT/);
  }

  for (const [id, resolved] of [[3, true], [4, false]]) {
    client.send({ type: 'reviewResolve', id, comment, resolved });
    assert.equal((await client.read('result', event => event.id === id)).action, 'reviewResolve');
    const changed = await client.reviews(event => event.threads[0]?.resolved === resolved);
    assert.equal(changed.threads[0].id, comment);
    assert.match(changed.threads[0].body, /You \(draft\): REVIEW_DRAFT/);
  }
  await client.close();
});
