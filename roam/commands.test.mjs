import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import test from 'node:test';
import { BACKGROUND_CONTEXT as context, PI_WORKSPACE, ThingsList, until, uuidv7, Workspace } from '@earendil-works/pi-roam/v1';
import { TemplatesKind } from '@earendil-works/pi-roam/v1/prompt';
import { AgentConversation } from '@earendil-works/pi-roam/v1/sessions';
import { owner, TEST_MODEL_PROVIDER, testModelProvider, testServer, within } from '@earendil-works/pi-roam/v1/testing';
import { open } from './client.mjs';
import { commands } from './commands.mjs';
import { settings } from './settings.mjs';

test('discover and submit a project prompt template as plain text', { timeout: 90000 }, async t => {
  const server = await testServer({ plugins: [TEST_MODEL_PROVIDER] }, context);
  t.after(() => server.close(context));
  const by = await owner(server, context);
  const host = await server.client(by, context);
  const workspace = await host.root(async ctx => (await ctx.get(Workspace, { workspace: PI_WORKSPACE })).info.value.workspace, context);
  const provider = await testModelProvider(server, { workspace, by }, context);
  const directory = join(server.home, 'project');
  const project = join(directory, '.pi/prompts');
  const user = join(server.home, '.config/pi/prompts');
  for (const folder of [project, user]) await mkdir(folder, { recursive: true });
  await writeFile(join(user, 'review.md'), 'User template');
  await writeFile(join(project, 'review.md'), '---\ndescription: Check changes\nargument-hint: file\n---\nReview $1 please');
  for (const name of ['compact', 'two words']) await writeFile(join(project, `${name}.md`), 'Not offered');
  const session = await open(host, context, null, directory);
  await settings(host, context, session, { type: 'setModel', provider, model: 'faux-1' });
  assert.deepEqual(await commands(host, context, session), [{
    label: '/review', kind: 'template', detail: 'file · Check changes', origin: join(project, 'review.md'),
  }]);
  await host.root(async ctx => {
    const feed = await ctx.get(AgentConversation, { session: session.id, conversation: session.conversation });
    await feed.submit({ parts: ['/review demo.txt'], whenBusy: 'followUp', requestId: uuidv7() }, ctx);
    const view = await until(feed.view, value => value?.entries.some(e => e.model?.some(m => m.role === 'user')), within('input', ctx));
    const input = view.entries.flatMap(e => e.model ?? []).find(m => m.role === 'user');
    assert.match(JSON.stringify(input.content), /Review demo.txt please/);
    const things = await ctx.get(ThingsList, { workspace, kind: TemplatesKind.name, from: '' });
    const { rows } = await until(things.list, () => true, ctx);
    const config = await ctx.get(TemplatesKind.contract, { workspace, thing: rows.at(-1).thing });
    await config.set({ project: false }, ctx);
  }, context);
  assert.deepEqual(await commands(host, context, session), [{
    label: '/review', kind: 'template', detail: 'User template', origin: join(user, 'review.md'),
  }]);
});
