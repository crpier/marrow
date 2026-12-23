import {
  int, KindName, listOf, obj, oneOf, opt, PLACED_PATH_PATTERN, plugin, Server, str,
  ThingsList, until, withTicks, WorkspaceId,
} from '@earendil-works/pi-roam/v1';
import { MachineId } from '@earendil-works/pi-roam/v1/environments';
import { TemplatesKind } from '@earendil-works/pi-roam/v1/prompt';
import { AgentKind, COMPACT_COMMAND } from '@earendil-works/pi-roam/v1/sessions';

// Read-only page contract, private to Roam 1.10.0's plugins/prompt/templates-list.ts.
// The worker expands /name on submit. Skills instead need structured mentions.
const templateRow = obj({
  position: int(), name: str(), description: str(), argumentHint: opt(str()),
  path: str(), source: oneOf('user', 'project'),
});
const templatesList = plugin('pi.prompt').remote('templates-list', {
  version: 1,
  params: {
    workspace: WorkspaceId, machine: MachineId,
    folder: str({ max: 4096, pattern: `^$|${PLACED_PATH_PATTERN}` }),
  },
  hostAddress: () => Server(),
  admission: obj({ kind: KindName, within: oneOf('machine', 'place') }),
  state: { status: oneOf('reading', 'failed', 'found'), templates: listOf(templateRow) },
});

async function effective(ctx, workspace, kind) {
  const things = await ctx.get(ThingsList, { workspace, kind: kind.name, from: '' });
  const { rows } = await until(things.list, () => true, ctx);
  const row = rows.at(-1);
  if (row?.letIn && !row.hidden) return ctx.get(kind.contract, { workspace, thing: row.thing });
}

export async function commands(host, context, { id: workspace, conversation }) {
  return host.root(async ctx => {
    const config = await effective(ctx, workspace, TemplatesKind);
    const switches = config && withTicks(config, 'read');
    if (!switches || !(switches.user.value || switches.project.value)) return [];
    const agent = await effective(ctx, workspace, AgentKind);
    if (!agent) return [];
    const settings = await until(agent.settings, () => true, ctx);
    const own = settings.rows.find(row => row.conversation === conversation);
    const location = own?.location ?? agent.location.value;
    if (!location) return [];
    const { machine, folder } = location;
    const list = await ctx.get(templatesList, { workspace, machine, folder });
    const status = await until(list.status, value => value !== 'reading', ctx);
    if (status !== 'found') throw new Error('Roam could not list prompt templates');
    const { rows } = await until(list.templates, () => true, ctx);
    // Roam lists project templates first. Resolve conflicts after filtering.
    const offered = new Map();
    for (const { source, name, description, argumentHint, path } of rows) {
      if (!switches[source].value || offered.has(name) || !/^\S+$/.test(name) || name === COMPACT_COMMAND) continue;
      const detail = argumentHint ? `${argumentHint} · ${description}` : description;
      offered.set(name, { label: `/${name}`, kind: 'template', detail, origin: path });
    }
    return [...offered.values()];
  }, context);
}
