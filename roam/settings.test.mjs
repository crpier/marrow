import assert from 'node:assert/strict';
import test from 'node:test';
import { BACKGROUND_CONTEXT as context, idOf, sessionOf, ThingsList, until, Workspace } from '@earendil-works/pi-roam/v1';
import { makeWorkspace, Things } from '@earendil-works/pi-roam/v1/server';
import { AgentKind, SessionWorkspace } from '@earendil-works/pi-roam/v1/sessions';
import { ids, owner, TEST_MODEL_PROVIDER, testModelProvider, testServer, within } from '@earendil-works/pi-roam/v1/testing';
import { settings } from './settings.mjs';

async function session(server, person) {
  const workspace = await server.host.root(async ctx => (await ctx.get(Things, {})).pi({}, ctx), context);
  const provider = await testModelProvider(server, { workspace, by: person }, context);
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

test('change settings as a person on a disposable Roam server', { timeout: 90000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const person = await owner(server, context);
  const id = await session(server, person);
  const host = await server.client(person, context);
  const conversation = await mainConversation(host, id);
  const run = (type, options = {}) => settings(host, context, { id, conversation }, { type, ...options });
  const { model, models } = await run('models');
  assert.equal(model.id, 'faux-1');
  assert.deepEqual(models.map(m => m.id), ['faux-1', 'faux-thinking']);
  await assert.rejects(run('thinking'), /unavailable/);
  assert.equal((await run('cycleModel')).model.id, 'faux-thinking');
  assert.ok((await run('thinking')).levels.includes('max'));
  assert.equal((await run('setThinking', { level: 'max' })).thinking, 'max');
  assert.equal((await run('cycleThinking')).thinking, 'off');
  await assert.rejects(run('setThinking', { level: 'unknown' }), /Invalid/);
  await assert.rejects(run('setModel', { provider: model.provider, model: 'unknown' }), /not offered/);
  await run('setModel', { provider: model.provider, model: model.id });
  assert.deepEqual((await run('state')).model, model);
  assert.equal((await run('rename', { name: 'Renamed' })).name, 'Renamed');
  const name = await host.root(async ctx => (await ctx.get(Workspace, { workspace: id })).info.value.name, context);
  assert.equal(name, 'Renamed');
  await assert.rejects(run('unsupported'), /Unsupported/);
});
