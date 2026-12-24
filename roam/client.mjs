import { lstat, mkdir, readFile, rename, rm, writeFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { homedir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { createHost, webSocketLink } from '@earendil-works/chord';
import { BACKGROUND_CONTEXT, withCancel } from '@earendil-works/chord/context';
import { Me, PI_WORKSPACE, RolePlaces, ThingsList, Workspace, until } from '@earendil-works/pi-roam/v1';
import { ThisDevice } from '@earendil-works/pi-roam/v1/environments';
import { AgentKind, SessionWorkspace } from '@earendil-works/pi-roam/v1/sessions';
import WebSocket from 'ws';

const state = process.env.XDG_STATE_HOME;
const folder = join(state && isAbsolute(state) ? state : join(homedir(), '.local/state'), 'marrow/roam');
const file = join(folder, 'device.json');
const loginHint = 'Run node roam/client.mjs login to sign in to Pi Roam.';

async function checkPrivate(path, directory) {
  const stat = await lstat(path);
  if (!(directory ? stat.isDirectory() : stat.isFile()) || stat.uid !== process.getuid() || (stat.mode & 0o077)) {
    throw new Error(`Expected private, user-owned ${path}`);
  }
}

// A fresh device sign-in only. Never consult a browser profile or Roam's own files.
async function credentials() {
  try {
    await checkPrivate(folder, true);
    await checkPrivate(file, false);
    return JSON.parse(await readFile(file, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT' || error instanceof SyntaxError) throw new Error(loginHint);
    throw error;
  }
}

export async function connect() {
  const { port, token } = await credentials();
  if (!Number.isInteger(port) || port < 1 || port > 65535 || typeof token !== 'string' || !token) {
    throw new Error(loginHint);
  }
  const { context, cancel } = withCancel(BACKGROUND_CONTEXT);
  const socket = new WebSocket(`ws://127.0.0.1:${port}/chord`, {
    headers: { authorization: `Bearer ${token}` }, handshakeTimeout: 10000,
  });
  const host = createHost({ onError: () => cancel(new Error('Pi Roam connection failed')) });
  socket.once('close', () => cancel(new Error('Pi Roam disconnected')));
  const close = async () => {
    cancel();
    try { await host.close(BACKGROUND_CONTEXT); } finally { socket.terminate(); }
  };
  try {
    host.connect(webSocketLink(socket), { principal: { kind: 'server' } }, context);
    await host.load([], context);
    const identity = await host.root(async ctx => {
      const me = (await ctx.get(Me, {})).me.value;
      if (me.kind !== 'person') throw new Error(loginHint);
      const root = await ctx.get(Workspace, { workspace: PI_WORKSPACE });
      return `${root.info.value.workspace}:${me.person}`;
    }, context);
    return { host, context, close, identity };
  } catch {
    await close();
    throw new Error(`Cannot connect to local Pi Roam. Check the server and port. ${loginHint}`);
  }
}

// Lists are only transmitted while watched. Keep server reads scoped to a root;
// browsing never holds AgentConversation or starts a session worker.
async function rows(list, ctx) {
  const watch = await list.watch(ctx);
  try { return watch.value.rows; } finally { await watch.stop(); }
}

async function thing(ctx, workspace, kind) {
  const things = await ctx.get(ThingsList, { workspace, kind: kind.name, from: '' });
  const row = (await rows(things.list, ctx)).findLast(item => !item.hidden && item.letIn);
  return row?.thing;
}

async function localDevice(ctx) {
  const machine = await thing(ctx, PI_WORKSPACE, ThisDevice);
  if (!machine) throw new Error('Pi Roam: This device is unavailable');
  return machine;
}

// A registered agent can precede its first worker report. Prefer its explicit
// choice, then the reported inherited location, then its main agent's choice.
function directories(machine, settings, main, fallback) {
  const choices = new Map(settings.map(row => [row.conversation, row.location]));
  const primary = choices.get(main) === undefined ? fallback : choices.get(main);
  return subagent => {
    let location = primary;
    if (subagent) {
      const own = choices.get(subagent.conversation);
      location = own === undefined ? subagent.location ?? primary : own;
    }
    if (location?.machine === machine && isAbsolute(location.folder)) return location.folder;
  };
}

async function session(ctx, machine, workspace, name, key) {
  const id = await thing(ctx, workspace, AgentKind);
  if (!id) return;
  const agent = await ctx.get(AgentKind.contract, { workspace, thing: id });
  const main = await until(agent.main, value => value !== null, ctx);
  let subagent;
  if (key !== undefined && key !== main) {
    subagent = (await rows(agent.subagents, ctx)).find(row => row.conversation === key);
    if (!subagent) throw new Error('Unknown or archived Roam subagent');
  }
  const settings = await rows(agent.settings, ctx);
  const directory = directories(machine, settings, main, agent.location.value)(subagent);
  if (!directory) return;
  return { id: workspace, name, directory, conversation: key ?? main, agentName: subagent?.name ?? null };
}

const status = { idle: 'Idle', busy: 'Working', failed: 'Failed', stopped: 'Stopped' };

// AgentKind lives on the server. Its conversations include archived agents,
// so only use them for the main run; subagents is the live registry.
export async function watchAgents(host, context, session, emit) {
  const workspace = session.id;
  const { machine, id } = await host.root(async ctx => ({
    machine: await localDevice(ctx), id: await thing(ctx, workspace, AgentKind),
  }), context);
  if (!id) throw new Error('Roam session has no accessible agent');
  const agent = await host.get(AgentKind.contract, { workspace, thing: id }, context);
  const watches = [];
  let closed = false;
  let previous;
  function publish() {
    const main = agent.main.value;
    if (closed || main === null) return;
    const directory = directories(machine, agent.settings.value.rows, main, agent.location.value);
    const primary = agent.conversations.value.rows.find(row => row.conversation === main);
    const agents = [{
      key: main, name: 'main', main: true, local: !!directory(), status: status[primary?.run.kind ?? 'idle'],
    }];
    for (const row of agent.subagents.value.rows) {
      if (row.conversation !== main) agents.push({
        key: row.conversation, name: row.name, main: false, local: !!directory(row), status: status[row.run.kind],
      });
    }
    const signature = JSON.stringify(agents);
    if (signature === previous) return;
    previous = signature;
    emit({ type: 'agents', agents });
  }
  async function close() {
    if (closed) return;
    closed = true;
    try { await Promise.all(watches.map(watch => watch.stop())); } finally { await agent.release(); }
  }
  try {
    await until(agent.main, key => key !== null, context);
    for (const member of [agent.main, agent.location, agent.settings, agent.conversations, agent.subagents]) {
      watches.push(await member.watch(context));
    }
    publish();
    for (const watch of watches) {
      watch.start(async call => {
        if (call.kind !== 'value') throw call.error;
        publish();
      });
      watch.closed.then(async end => {
        if (closed) return;
        await close();
        emit({ type: 'error', message: end.error?.message ?? `Roam agent watch ${end.kind}` });
      });
    }
    return close;
  } catch (error) {
    await close();
    throw error;
  }
}

export async function list(host, context) {
  const { machine, places } = await host.root(async ctx => {
    const machine = await localDevice(ctx);
    const all = await ctx.get(RolePlaces, {
      under: PI_WORKSPACE, kind: SessionWorkspace.name, containers: false, makes: '', activity: true,
    });
    return { machine, places: await rows(all.list, ctx) };
  }, context);
  const recent = [...places].sort((a, b) => (b.activity?.touchedAt ?? 0) - (a.activity?.touchedAt ?? 0));
  const result = [];
  for (let i = 0; i < recent.length; i += 8) {
    const batch = await Promise.all(recent.slice(i, i + 8).map(({ workspace, name }) =>
      host.root(ctx => session(ctx, machine, workspace, name), context)));
    for (const item of batch) {
      if (item) result.push({ id: item.id, name: item.name, directory: item.directory });
    }
  }
  return result;
}

export async function open(host, context, id, directory, conversationKey) {
  return host.root(async ctx => {
    const machine = await localDevice(ctx);
    if (id === null) {
      if (conversationKey !== undefined) throw new Error('Select a Roam session before choosing an agent');
      if (!isAbsolute(directory)) throw new Error('Expected an absolute Roam working directory');
      const root = await ctx.get(Workspace, { workspace: PI_WORKSPACE });
      const made = await root.makeWorkspace({
        kind: SessionWorkspace.name, name: 'New session',
        input: {
          nameFromFirstMessage: true, shared: false,
          location: { kind: 'folder', location: { machine, folder: directory } },
        },
      }, ctx);
      id = made.workspace;
    }
    const { info } = await ctx.get(Workspace, { workspace: id });
    if (!info.value.present || info.value.kind !== SessionWorkspace.name) throw new Error('Not a live Roam session');
    const item = await session(ctx, machine, id, info.value.name, conversationKey);
    if (!item) throw new Error('Expected an accessible session on This device');
    return item;
  }, context);
}

if (import.meta.main) {
  try {
    if (process.argv.length !== 3 || process.argv[2] !== 'login') throw new Error(loginHint);
    await mkdir(folder, { recursive: true, mode: 0o700 });
    await checkPrivate(folder, true);
    const { login } = await import('./login.mjs');
    const device = await login();
    const temp = `${file}.${randomUUID()}`;
    try {
      await writeFile(temp, JSON.stringify(device), { flag: 'wx', mode: 0o600 });
      await rename(temp, file);
    } finally { await rm(temp, { force: true }); }
    console.log('Signed in. Manage this device in Pi Roam → Your settings → Sign-ins and security.');
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
