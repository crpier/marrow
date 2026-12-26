import assert from 'node:assert/strict';
import { EventEmitter, on } from 'node:events';
import test from 'node:test';
import { BACKGROUND_CONTEXT as context, idOf, sessionOf, ThingsList, until, uuidv7 } from '@earendil-works/pi-roam/v1';
import { makeWorkspace, Things } from '@earendil-works/pi-roam/v1/server';
import { AgentKind, SessionWorkspace } from '@earendil-works/pi-roam/v1/sessions';
import { callAnswer, ids, owner, TEST_MODEL_PROVIDER, testModelProvider, testServer, within } from '@earendil-works/pi-roam/v1/testing';
import { attach } from './conversation.mjs';

async function session(server, person) {
  const workspace = await server.host.root(async ctx => (await ctx.get(Things, {})).pi({}, ctx), context);
  const script = [
    callAnswer('bash', { command: 'echo hello' }), 'Done.',
    callAnswer('bash', { command: 'echo running; sleep 10' }), 'Finished.',
  ];
  const provider = await testModelProvider(server, { workspace, by: person, script }, context);
  const model = { provider, model: ids.model('faux-1'), thinking: 'off' };
  const by = { kind: 'person', person: person.person };
  return server.host.root(async ctx => {
    const made = await makeWorkspace(await ctx.get(Things, {}), SessionWorkspace,
      { workspace, by, name: 'Test', input: { model } }, ctx);
    return sessionOf(made.workspace);
  }, context);
}

async function mainConversation(host, id) {
  return host.root(async ctx => {
    const things = await ctx.get(ThingsList, { workspace: id, kind: AgentKind.name, from: '' });
    const { rows } = await until(things.list, list => list.rows.length > 0, within('agent', ctx));
    const agent = await ctx.get(AgentKind.contract, { workspace: id, thing: idOf(AgentKind, rows[0]) });
    return until(agent.main, key => key !== null, within('conversation', ctx));
  }, context);
}

test('watch and submit as a person on a disposable Roam server', { timeout: 90000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const person = await owner(server, context);
  const id = await session(server, person);
  const host = await server.client(person, context);
  const conversation = await mainConversation(host, id);
  const events = new EventEmitter();
  const updates = on(events, 'update', { signal: t.signal });
  async function next(predicate) {
    for (;;) {
      const { value: [event] } = await updates.next();
      if (event.type === 'error') throw new Error(event.message);
      if (predicate(event)) return event;
    }
  }
  const feed = await attach(host, context, { id, conversation }, event => events.emit('update', event));
  try {
    const initial = await next(event => event.stats.context.window !== null);
    assert.deepEqual(initial.messages, []);
    assert.equal(initial.stats.context.window, 128000);
    await assert.rejects(feed.compact('Keep key facts'), /nothing to compact/i);
    await feed.send('Hello!', 'followUp', uuidv7());
    await next(event => event.busy);
    const view = await next(event => !event.busy);
    assert.deepEqual(view.messages.map(m => m.role), ['user', 'assistant', 'toolResult', 'assistant']);
    assert.equal(view.messages[0].content[0].text, 'Hello!');
    assert.equal(view.messages[1].content[0].name, 'bash');
    assert.match(view.messages[2].content[0].text, /hello/);
    assert.equal(view.messages[3].content[0].text, 'Done.');
    assert.ok(Number.isFinite(view.stats.tokens.total));
    assert.equal(view.stats.model, 'faux-1');
    assert.equal(view.stats.context.window, 128000);
    assert.ok(view.stats.context.used > 0);

    await feed.send('Start again', 'steer', uuidv7());
    await next(event => event.busy && event.messages.at(-1)?.content[0]?.text?.includes('running'));
    await feed.send('After', 'followUp', uuidv7());
    await feed.send('Now', 'steer', uuidv7());
    const queued = await next(event => event.steering.length && event.followUp.length);
    assert.deepEqual(queued.steering, ['Now']);
    assert.deepEqual(queued.followUp, ['After']);
    await feed.abort();
    const stopped = await next(event => !event.busy);
    assert.deepEqual(stopped.steering, []);
    assert.deepEqual(stopped.followUp, []);
  } finally {
    await updates.return();
    await feed.close();
  }
});
