// One pipe per Marrow attachment. Closing this pipe never stops a Roam turn.
import { randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { connect, list, open, watchAgents } from './client.mjs';
import { attach } from './conversation.mjs';
import { commands } from './commands.mjs';
import { watchReview } from './review.mjs';
import { settings } from './settings.mjs';

const output = process.stdout;
function emit(event) {
  const line = JSON.stringify(event) + '\n';
  if (Buffer.byteLength(line) > 16 * 1024 * 1024 || output.writableLength > 16 * 1024 * 1024) {
    throw new Error('Roam update exceeds Marrow’s size limit');
  }
  output.write(line);
}

// Only the latest view matters while the reader is busy. Never drop acknowledgments.
let latest, timer;
function flush() {
  timer = undefined;
  if (output.writableNeedDrain) {
    timer = setTimeout(flush, 50);
  } else if (latest) {
    emit(latest);
    latest = undefined;
  }
}
function watch(event) {
  if (event.type !== 'view') return emit(event);
  latest = event;
  timer ??= setTimeout(flush, 50);
}

async function run() {
  const { host, context, identity, close } = await connect();
  let current, conversation, stopRoster, review;
  const configure = action => settings(host, context, current, action);
  async function start(id, directory, key) {
    const next = await open(host, context, id, directory, key);
    const pending = [];
    let live = false;
    const receive = event => {
      if (!live) pending.push(event);
      else if (current === next) watch(event);
    };
    // Keep the old transcript live until the replacement is readable. After
    // commit, ignore any late frames from the old hold, including its queue.
    const handle = await attach(host, context, next, receive);
    // A session owns one roster subscription across conversation switches.
    const sameSession = current?.id === next.id;
    let closeRoster = stopRoster;
    try {
      if (!sameSession) {
        closeRoster = await watchAgents(host, context, next, event => {
          if (!live) pending.push(event);
          else if (current.id === next.id) emit(event);
        });
      }
    } catch (error) {
      await handle.close();
      throw error;
    }
    const previous = conversation;
    const previousRoster = sameSession ? undefined : stopRoster;
    const previousReview = sameSession ? undefined : review;
    if (!sameSession) review = undefined;
    stopRoster = closeRoster;
    current = next;
    conversation = handle;
    latest = undefined;
    live = true;
    emit({ type: 'attached', id: next.id, name: next.name, directory: next.directory,
      agentName: next.agentName, conversation: next.conversation,
      key: JSON.stringify([identity, next.id, next.conversation]), fresh: !!previous });
    for (const event of pending) watch(event);
    pending.length = 0;
    if (review && !review.closed) void review.refresh(next.directory);
    await Promise.allSettled([previous?.close(), previousRoster?.(), previousReview?.close()]);
    // Missing Configure permission must not prevent reading a conversation.
    const state = await configure({type:'state'}).catch(() => null);
    if (state) emit({...state, type:'state'});
  }
  try {
    if (process.argv[2] === 'list') {
      emit({type:'sessions', sessions:await list(host, context)});
      return;
    }
    const lines = createInterface({input:process.stdin, terminal:false});
    for await (const line of lines) {
      const action = JSON.parse(line);
      if (!conversation) {
        if (action.type !== 'open' || action.version !== 1) throw new Error('Incompatible Marrow bridge');
        await start(action.session, action.directory);
        continue;
      }
      if (output.writableNeedDrain) await once(output, 'drain');
      const {type, id} = action;
      try {
        switch (type) {
          case 'review':
            if (!review || review.closed) review = await watchReview(host, context, current, emit);
            else await review.refresh(current.directory);
            continue;
          case 'reviewReply':
          case 'reviewResolve':
            if (!review || review.closed) throw new Error('Open the Roam review first');
            await review.act(action);
            break;
          case 'templates':
            // Discovery is optional. Do not hold up sending or stopping a turn.
            commands(host, context, current).then(
              templates => emit({ type, id, templates }),
              error => emit({ type: 'result', action: type, id, error: error.message }),
            );
            continue;
          case 'send':
            await conversation.send(action.text, action.whenBusy, randomUUID());
            break;
          case 'abort': await conversation.abort(); break;
          case 'compact':
            // Compact resolves only when the model finishes. Keep accepting Stop.
            conversation.compact(action.instructions).then(
              () => emit({type:'result', action:type, id}),
              error => emit({type:'result', action:type, id, error:error.message}),
            );
            continue;
          case 'select':
            if (typeof action.key !== 'string' || !action.key) throw new Error('Missing agent key');
            await start(current.id, current.directory, action.key);
            continue;
          case 'new': await start(null, current.directory); continue;
          default: {
            const state = await configure(action);
            emit({...state, type:'state', action:type, id});
            continue;
          }
        }
        emit({type:'result', action:type, id});
      } catch (error) {
        emit({type:'result', action:type, id, error:error.message || 'Roam refused the request'});
      }
    }
  } finally {
    clearTimeout(timer);
    await Promise.allSettled([conversation?.close(), stopRoster?.(), review?.close()]);
    await close();
  }
}

try {
  await run();
} catch (error) {
  emit({type:'error', message:error.message || 'Cannot connect to Pi Roam'});
  process.exitCode = 1;
}
