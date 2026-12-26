import { withCancel } from '@earendil-works/chord/context';
import { withTicks } from '@earendil-works/pi-roam/v1';
import { inputAuthor, saidParts } from '@earendil-works/pi-roam/v1/harness';
import { AgentConversation } from '@earendil-works/pi-roam/v1/sessions';
import { contextUsage } from './context.mjs';
import { contextWindow } from './settings.mjs';

// Like Roam's transcript, show what the sender wrote, not the sender envelope,
// chat digest or mention expansions that went to the model.
function said(entry, content) {
  return inputAuthor(entry) ? saidParts(content, entry) : content;
}

function queueText(item) {
  const content = said(item.entry, item.content);
  return typeof content === 'string' ? content : content.map(p => p.text ?? '[image]').join('\n\n');
}

function stats(ledger) {
  if (!ledger) return;
  const tokens = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 };
  let cost = 0;
  for (const bucket of [ledger.models, ledger.tools]) {
    for (const usage of Object.values(bucket)) {
      for (const key of ['input', 'output', 'cacheRead', 'cacheWrite']) tokens[key] += usage[key];
      tokens.total += usage.totalTokens;
      cost += usage.cost.total;
    }
  }
  return { tokens, cost };
}

const bytes = value => Buffer.byteLength(JSON.stringify(value)) + 1;
const clip = (text, limit) => text.length <= limit ? text : `${text.slice(0, limit).toWellFormed()}… [truncated]`;

// Chord shares immutable entries across frames. Measure each committed message
// once, not every time the live assistant gains a token.
const measured = new WeakMap();
function project(source, entry) {
  const cached = measured.get(source);
  if (cached) return cached;
  const { role, timestamp, content } = source;
  let message = source;
  if (entry?.kind === 'pi.compaction') {
    const text = content[0].text;
    const summary = text.match(/<summary>\n(.*)\n<\/summary>$/s)?.[1] ?? text;
    message = { role: 'compactionSummary', timestamp, summary: clip(summary, 10000) };
  } else if (role === 'user') {
    message = { role, timestamp, content: said(entry, content) };
  }
  // Never flatten thinking into visible reply text, even when clipping.
  let size = bytes(message);
  if (size > 65536) {
    const parts = typeof message.content === 'string' ? [{ type: 'text', text: message.content }] : message.content;
    const blocks = [];
    let remaining = 60000;
    for (const part of parts.slice(0, 256)) {
      let block = part;
      if (part.type === 'text') block = { type: 'text', text: clip(part.text, 8192) };
      if (part.type === 'thinking') block = { type: 'thinking', thinking: clip(part.thinking, 8192) };
      if (part.type === 'toolCall' && bytes(part) > remaining) {
        block = { type: 'toolCall', id: part.id, name: part.name, arguments: { omitted: true } };
      }
      remaining -= bytes(block);
      if (remaining < 0) break;
      blocks.push(block);
    }
    if (blocks.length < parts.length) blocks.push({ type: 'text', text: '[truncated]' });
    const { toolCallId, toolName, isError, partial } = message;
    message = { role, timestamp, toolCallId, toolName, isError, partial, content: blocks };
    size = bytes(message);
  }
  const result = { message, size };
  measured.set(source, result);
  return result;
}

function snapshot(value, window) {
  const { entries, docs } = value;
  const live = docs['pi.live'] ?? {};
  const messages = [];
  for (const entry of entries) {
    for (const source of entry.model ?? []) {
      if (['user', 'assistant', 'toolResult'].includes(source.role)) messages.push(project(source, entry));
    }
  }
  for (const tool of live.tools ?? []) {
    if (tool.entry === undefined && tool.output) {
      messages.push(project({ role: 'toolResult', partial: true, toolCallId: tool.callId, toolName: tool.name,
        content: [{ type: 'text', text: tool.output }] }));
    }
  }
  if (live.generation?.message) messages.push(project(live.generation.message));
  if (live.runFailure) {
    const { reason, detail } = live.runFailure;
    messages.push(project({ role: 'assistant', content: [], stopReason: 'error', errorMessage: clip(detail ?? reason, 4096) }));
  }
  const agent = docs['pi.agent'];
  const figures = { ...stats(docs['pi.usage']), context: contextUsage(value, window) };
  if (agent?.model) {
    figures.model = agent.model.modelId;
    figures.thinking = agent.thinkingLevel ?? 'off';
  }
  const view = { type: 'view', busy: live.run !== undefined, messages: [], steering: [], followUp: [], stats: figures };
  let remaining = 400 * 1024;
  for (const { message, size } of messages.reverse()) {
    remaining -= size;
    if (remaining < 0) break;
    view.messages.unshift(message);
  }
  remaining = 64 * 1024;
  for (const item of docs['pi.inbox']?.items ?? []) {
    if (item.mode !== 'steer' && item.mode !== 'followUp') continue;
    const text = clip(queueText(item), 8192);
    remaining -= bytes(text);
    if (remaining < 0) break;
    (item.mode === 'steer' ? view.steering : view.followUp).push(text);
  }
  return view;
}

export async function attach(host, context, { id, conversation }, emit) {
  const feed = await host.get(AgentConversation, { session: id, conversation }, context);
  function requireTick(tick) {
    const access = withTicks(feed, tick);
    if (!access) throw new Error(`Roam: missing ${tick} permission`);
    return access;
  }
  let watch;
  let closed = false;
  // Model metadata is optional. Never hold up an attachment or publish a
  // late lookup with an older transcript or a different model's capacity.
  let lookup, model, latest, window = null;
  function update(value) {
    latest = value;
    const next = value.docs['pi.agent']?.model;
    if (model?.provider !== next?.provider || model?.modelId !== next?.modelId) {
      lookup?.cancel();
      lookup = undefined;
      model = next;
      window = null;
      if (model) {
        const request = withCancel(context);
        lookup = request;
        void contextWindow(host, request.context, model).catch(() => null).then(size => {
          if (closed || lookup !== request || !size) return;
          window = size;
          try { emit(snapshot(latest, window)); }
          catch (error) { emit({ type: 'error', message: error?.message ?? String(error) }); }
        });
      }
    }
    emit(snapshot(value, window));
  }
  async function close() {
    if (closed) return;
    closed = true;
    lookup?.cancel();
    try { await watch?.stop(); } finally { await feed.release(); }
  }
  try {
    watch = await requireTick('read').view.watch(context);
    if (!watch.value) throw new Error('Roam conversation not found');
    update(watch.value);
    watch.start(async call => {
      if (closed) return;
      try {
        if (call.kind !== 'value') throw call.error;
        if (!call.value) throw new Error('Roam conversation not found');
        update(call.value);
      } catch (error) {
        emit({ type: 'error', message: error?.message ?? String(error) });
      }
    });
    watch.closed.then(end => {
      if (!closed) emit({ type: 'error', message: end.error?.message ?? `Roam watch ${end.kind}` });
    });
  } catch (error) {
    await close();
    throw error;
  }
  return {
    async send(text, whenBusy, requestId) {
      await requireTick('send').submit({ parts: [text], whenBusy, requestId }, context);
    },
    async abort() {
      await requireTick('stop').abort(context);
    },
    async compact(instructions) {
      await requireTick('configure').compact(instructions ? { instructions } : {}, context);
    },
    close,
  };
}
