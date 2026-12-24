import { lstat, realpath } from 'node:fs/promises';
import { dirname, join, win32 } from 'node:path';
import { Me, PI_WORKSPACE, ThingsList, until } from '@earendil-works/pi-roam/v1';
import { ThisDevice } from '@earendil-works/pi-roam/v1/environments';
import { COMMENT_MAX, Vcs } from '@earendil-works/pi-roam/v1/vcs';

// Look only above the selected agent's folder. Never run Git, read a gitfile,
// or probe a different machine's or checkout's paths from a comment.
async function repositoryOf(directory) {
  try {
    let root = await realpath(directory);
    for (;;) {
      const marker = await lstat(join(root, '.git')).catch(error => {
        if (error.code !== 'ENOENT') throw error;
      });
      if (marker) return marker.isDirectory() || marker.isFile() ? root : null;
      if (root === dirname(root)) return null;
      root = dirname(root);
    }
  } catch { return null; }
}

async function safePath(root, path) {
  const parts = path.split('/');
  if (win32.parse(path).root || /[\\\x00-\x1f\x7f]/.test(path) || parts.length > 128 ||
      parts.some(part => !part || part === '.' || part === '..')) return false;
  let at = root;
  for (const [i, part] of parts.entries()) {
    at = join(at, part);
    try {
      const entry = await lstat(at);
      if (i === parts.length - 1) return entry.isFile();
      if (!entry.isDirectory()) return false;
    } catch (error) {
      // A deleted file can still have a thread on the old side.
      return error.code === 'ENOENT';
    }
  }
  return false;
}

// The comments list is session-wide. Only expose this person's drafts, even
// when another person's draft is a reply to an otherwise visible thread.
function threadsOf({ rows, moreAfter }, { person, machine }) {
  const roots = [];
  const replies = new Map();
  const tooLarge = () => new Error('Review exceeds Marrow’s size limit; open it in Pi Roam');
  if (moreAfter || rows.length > 4096) throw tooLarge();
  let remaining = 4 * 1024 * 1024;
  for (const row of rows) {
    const mine = row.author.kind === 'person' && row.author.person === person;
    if (row.state === 'draft' && !mine) continue;
    const author = row.author.kind === 'agent' ? 'Agent' : mine ? 'You' : row.authorName;
    const text = `${author}${row.state === 'draft' ? ' (draft)' : ''}: ${row.body}`;
    remaining -= Buffer.byteLength(JSON.stringify(text)) + 4;
    if (remaining < 0) throw tooLarge();
    if (row.parent) {
      if (!replies.has(row.parent)) replies.set(row.parent, []);
      replies.get(row.parent).push(text);
    } else {
      const { root, path, side, line, endLine, quote } = row.anchor;
      const thread = {
        id: row.comment, root, path, side, line, endLine, quote: quote.join('\n'), body: text,
        resolved: row.state === 'resolved', local: row.anchor.machine === machine, draft: row.state === 'draft',
      };
      // Reject the whole snapshot rather than shortening an anchor used for navigation.
      remaining -= Buffer.byteLength(JSON.stringify({ ...thread, body: '' })) + 1;
      if (remaining < 0) throw tooLarge();
      roots.push(thread);
    }
  }
  for (const thread of roots) {
    const answers = replies.get(thread.id);
    if (answers) thread.body = [thread.body, ...answers].join('\n\n');
  }
  return roots;
}

export async function watchReview(host, context, { id: session, directory }, emit) {
  const reader = await host.root(async ctx => {
    const me = (await ctx.get(Me, {})).me.value;
    if (me.kind !== 'person') throw new Error('Review requires a signed-in person');
    const devices = await ctx.get(ThingsList, { workspace: PI_WORKSPACE, kind: ThisDevice.name, from: '' });
    const { rows } = await until(devices.list, () => true, ctx);
    return { person: me.person, machine: rows.find(row => row.letIn && !row.hidden)?.thing };
  }, context);
  const vcs = await host.get(Vcs, { session }, context);
  let watch, closed = false, threads = [];
  async function close() {
    if (closed) return;
    closed = true;
    try { await watch?.stop(); } finally { await vcs.release(); }
  }
  // A new conversation in this session may be in another checkout. Discard
  // any old folder's pending filesystem checks when the selection changes.
  let revision = 0;
  async function refresh(folder = directory) {
    directory = folder;
    const version = ++revision;
    try {
      const next = threadsOf(watch.value, reader);
      const repository = await repositoryOf(folder);
      const checked = new Map();
      for (const thread of next) {
        if (closed || version !== revision) return;
        if (!thread.local || thread.root !== repository) {
          thread.local = false;
          continue;
        }
        if (!checked.has(thread.path)) checked.set(thread.path, await safePath(repository, thread.path));
        thread.local = checked.get(thread.path);
      }
      if (closed || version !== revision) return;
      threads = next;
      emit({ type: 'reviews', session, repository, threads });
    } catch (error) {
      if (!closed && version === revision) fail(error);
    }
  }
  function fail(error) {
    revision++;
    threads = [];
    emit({ type: 'result', action: 'review', error: error?.message || 'Roam review unavailable' });
  }
  try {
    watch = await vcs.comments.watch(context);
    await refresh();
    watch.start(async call => {
      if (closed) return;
      if (call.kind !== 'value') return fail(call.error);
      await refresh();
    });
    watch.closed.then(end => {
      if (closed) return;
      fail(end.error ?? new Error(`Roam review watch ${end.kind}`));
      return close();
    });
  } catch (error) {
    await close();
    throw error;
  }
  return {
    close, refresh, get closed() { return closed; },
    async act({ type, comment, body, resolved }) {
      const thread = threads.find(row => row.id === comment);
      if (closed || !thread?.local) throw new Error('Review thread unavailable; refresh the review');
      if (type === 'reviewReply') {
        if (typeof body !== 'string' || !body.trim() || body.length > COMMENT_MAX) {
          throw new Error(`Expected a non-empty reply of at most ${COMMENT_MAX} characters`);
        }
        // As a person, reply creates a draft. Vcs.send would publish *all* drafts.
        await vcs.reply({ comment, body }, context);
      } else if (type === 'reviewResolve' && typeof resolved === 'boolean') {
        if (thread.draft) throw new Error('Draft threads cannot be resolved');
        await vcs.resolve({ comment, resolved }, context);
      } else throw new Error('Invalid review action');
    },
  };
}
