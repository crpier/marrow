import {
  idOf, listOf, obj, plugin, Server, str, ThingsList, until, withTicks, Workspace,
} from '@earendil-works/pi-roam/v1';
import { THINKING_LEVELS } from '@earendil-works/pi-roam/v1/harness';
import { ModelInfo, ModelsRefreshedAt, ProviderId, SessionModels } from '@earendil-works/pi-roam/v1/providers';
import { AgentKind, ConversationChoice } from '@earendil-works/pi-roam/v1/sessions';

// SessionModels.list is worker-only. Like the web picker, read each listed
// provider's page-visible rows. Roam 1.10.0 doesn't export this contract
// (plugins/providers/own.ts); recheck its fingerprint on upgrades.
const providerModels = plugin('pi.providers').remote('model-provider-models', {
  version: 1,
  params: { provider: ProviderId },
  hostAddress: () => Server(),
  admission: obj({}),
  state: { providerName: str(), refreshedAt: ModelsRefreshedAt, defined: str(), models: listOf(ModelInfo) },
});

export function contextWindow(host, context, { provider, modelId }) {
  return host.root(async ctx => {
    const source = await ctx.get(providerModels, { provider });
    const { rows } = await until(source.models, () => true, ctx);
    return rows.find(row => row.model === modelId)?.contextWindow ?? null;
  }, context);
}

async function catalog(ctx, workspace) {
  const list = await ctx.get(SessionModels, { workspace, agents: 'own' });
  await until(list.complete, complete => complete, ctx);
  const groups = await Promise.all(list.providers.value.map(async provider => {
    const source = await ctx.get(providerModels, { provider });
    const { rows } = await until(source.models, () => true, ctx);
    return rows.map(({ model, reasoning }) => ({ provider, model, reasoning }));
  }));
  return groups.flat();
}

async function setChoice(ctx, { id: workspace, conversation }, model) {
  const things = await ctx.get(ThingsList, { workspace, kind: AgentKind.name, from: '' });
  const { rows } = await until(things.list, () => true, ctx);
  const own = rows.find(row => row.from === null);
  if (!own) throw new Error('Roam session has no accessible agent');
  const agent = await ctx.get(AgentKind.contract, { workspace, thing: idOf(AgentKind, own) });
  const configure = withTicks(agent, 'configure');
  if (!configure) throw new Error('Roam: missing configure permission');
  await configure.setModel({ conversation, model }, ctx);
}

function describe({ provider, model }) {
  return { provider, id: model, input: ['text'] };
}

export async function settings(host, context, session, action) {
  const { id, conversation } = session;
  return host.root(async ctx => {
    const choice = await ctx.get(ConversationChoice, { session: id, conversation });
    const current = choice.model.value;
    function state(value = current) {
      return { model: value ? describe(value) : null, thinking: value?.thinking ?? null };
    }
    let next;
    switch (action.type) {
      case 'state': return state();
      case 'rename': {
        const place = await ctx.get(Workspace, { workspace: id });
        const rename = withTicks(place, 'rename');
        if (!rename) throw new Error('Roam: missing rename permission');
        await rename.setName({ name: action.name }, ctx);
        return { ...state(), name: action.name };
      }
      case 'models': return { ...state(), models: (await catalog(ctx, id)).map(describe) };
      case 'cycleModel':
      case 'setModel': {
        const models = await catalog(ctx, id);
        if (!models.length) throw new Error('No models offered to this Roam session');
        const cycle = action.type === 'cycleModel';
        const target = cycle ? current : action;
        const index = models.findIndex(m => m.provider === target?.provider && m.model === target?.model);
        const selected = cycle ? models[(index + 1) % models.length] : models[index];
        if (!selected) throw new Error('Model not offered to this Roam session');
        next = { provider: selected.provider, model: selected.model, thinking: current?.thinking ?? 'medium' };
        break;
      }
      case 'thinking':
      case 'cycleThinking':
      case 'setThinking': {
        if (!current) throw new Error('Choose a Roam model first');
        const models = await catalog(ctx, id);
        const selected = models.find(m => m.provider === current.provider && m.model === current.model);
        if (!selected?.reasoning) throw new Error('Thinking unavailable for this Roam model');
        if (action.type === 'thinking') return { ...state(), levels: THINKING_LEVELS };
        const thinking = action.type === 'cycleThinking'
          ? THINKING_LEVELS[(THINKING_LEVELS.indexOf(current.thinking) + 1) % THINKING_LEVELS.length]
          : action.level;
        if (!THINKING_LEVELS.includes(thinking)) throw new Error('Invalid Roam thinking level');
        next = { ...current, thinking };
        break;
      }
      default: throw new Error(`Unsupported Roam action: ${action.type}`);
    }
    await setChoice(ctx, session, next);
    return state(next);
  }, context);
}
