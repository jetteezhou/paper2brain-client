// node --test dsh-plugin/test.mjs: the plugin runs only the allowed calls, as the owner, and reports failures instead of throwing
import assert from 'node:assert/strict'
import test from 'node:test'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { run, ALLOW, writeToken, promptWith, permission } from './index.js'

const S = 'session-11111111-1111-1111-1111-111111111111'

test('only the allowed calls reach the host, with the peer and named args', async () => {
  const seen = []
  const gateway = { invoke: async (r) => { seen.push(r); if (r.method === 'cancel') throw Object.assign(new Error('busy'), { code: 'session/x' }); return { items: [] } } }
  const peer = { principal: { kind: 'owner' } }
  assert.deepEqual(await run({ method: 'session.list', args: { _request: {} } }, gateway, peer), { ok: true, value: { items: [] } })
  assert.deepEqual(seen[0], { namespace: 'session', method: 'list', args: { _request: {} }, signal: undefined, peer })
  assert.deepEqual(await run({ method: 'session.cancel', args: {} }, gateway, peer), { ok: false, error: 'busy', code: 'session/x' })
  assert.equal((await run({ method: 'settings.update', args: {} }, gateway, peer)).ok, false)
  assert.equal(seen.length, 2)
  assert.ok(!ALLOW.has('credentials.set') && !ALLOW.has('settings.update'))
})

test('a turn token goes into that task\'s bin/p2bot only, replacing just the token', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'p2bot-'))
  process.env.P2BOT_HOME = home
  const bin = path.join(home, 'abcdef0123456789', 'bin')
  fs.mkdirSync(bin, { recursive: true })
  fs.writeFileSync(path.join(bin, 'p2bot'), "#!/bin/sh\nP2BOT_SERVER=https://x P2BOT_TURN=old.bt-1.s PYTHONPATH=/r exec python3 -m p2b_client.bot \"$@\"\n")
  const token = 'lib.bt-' + 'a'.repeat(32) + '.secret-_x'
  assert.deepEqual(writeToken({ task: 'abcdef0123456789', token }), { ok: true, value: null })
  assert.equal(fs.readFileSync(path.join(bin, 'p2bot'), 'utf8').split('\n')[1], `P2BOT_SERVER=https://x P2BOT_TURN=${token} PYTHONPATH=/r exec python3 -m p2b_client.bot "$@"`)
  assert.equal(writeToken({ task: '../../etc/passwdx', token }).ok, false)
  assert.equal(writeToken({ task: 'abcdef0123456789', token: 'x; rm -rf ~' + 'a'.repeat(20) }).ok, false)
  assert.equal(writeToken({ task: '0000000000000000', token }).ok, false)  // no folder: the server lets the runner do the turn
})

test('what the agent asks is read from the open requests and the projection, and answered where it waits', async () => {
  const ev = (eventId, event, request, agentId = S) => ({ id: eventId, frame: { eventId, event, agentId, request } })
  const questions = [{ id: 'a', question: '选哪个？', options: [{ label: 'x' }] }]
  const settled = []
  const gateway = {
    pendingRemoteEvents: new Map([['e1', ev('e1', 'user-questions/request', { questions })], ['e2', ev('e2', 'approval/request', { toolName: 'bash', reason: 'rm' })],
      ['e3', ev('e3', 'approval/request', { toolName: 'other' }, 'session-22222222-2222-2222-2222-222222222222')]]),
    settleRemoteEvent: (p, outcome) => settled.push([p.id, outcome]),
    invoke: async (r) => (r.namespace === 'session'
      ? { values: { userQuestions: { active: [{ callId: 'c1', state: 'continued', questions }, { callId: 'c2', state: 'open', questions }] } } }
      : (r.args.callId === 'c1')),
  }
  const items = (await run({ method: 'p2bot.pending', args: { session: S } }, gateway, {})).value
  assert.deepEqual(items.map((i) => [i.kind, i.id]), [['question', 'e1'], ['approval', 'e2'], ['question', 'c1']])  // not the other session's, not the one still open in the projection
  assert.equal((await run({ method: 'p2bot.pending', args: { session: '../x' } }, gateway, {})).ok, false)
  const mine = { answers: [{ id: 'a', selected: ['x'] }] }
  assert.equal((await run({ method: 'p2bot.answer', args: { session: S, id: 'e1', value: { answers: [{ id: 'zzz', selected: [] }] } } }, gateway, {})).ok, false)
  assert.equal((await run({ method: 'p2bot.answer', args: { session: S, id: 'e1', value: mine } }, gateway, {})).ok, true)
  assert.equal((await run({ method: 'p2bot.answer', args: { session: S, id: 'e2', value: 'allowed-once' } }, gateway, {})).ok, true)
  assert.deepEqual(settled, [['e1', { kind: 'result', value: mine }], ['e2', { kind: 'result', value: 'allowed-once' }]])
  assert.equal((await run({ method: 'p2bot.answer', args: { session: S, id: 'c1', value: mine } }, gateway, {})).ok, true)  // continued: through the API
  assert.equal((await run({ method: 'p2bot.answer', args: { session: S, id: 'gone', value: mine } }, gateway, {})).ok, false)
})

test('the groups and the running jobs are the first frame of their streams, which are let go of', async () => {
  const opened = []
  const frames = { 'workspace/follow': { type: 'baseline', value: { items: [{ workspaceId: 'w', sessionIds: [S] }], archivedSessionIds: [], pinnedSessionIds: [S] } },
    'job/list': { type: 'rows', jobs: [{ id: 'j1', kind: 'bash', label: 'sleep', status: 'running', startedAt: 1, output: { total: 5 } }, { id: 'j2', status: 'succeeded' }] } }
  const gateway = { stream: async (r) => { opened.push(r); return (async function* () { yield frames[`${r.namespace}/${r.method}`]; await new Promise(() => {}) })() } }
  assert.deepEqual((await run({ method: 'p2bot.workspaces', args: {} }, gateway, {})).value.pinnedSessionIds, [S])
  assert.deepEqual((await run({ method: 'p2bot.jobs', args: { session: S } }, gateway, {})).value, [{ id: 'j1', kind: 'bash', label: 'sleep', status: 'running', at: 1, bytes: 5 }])
  assert.equal(opened[1].args.request.sessionId, S)
  assert.ok(opened.every((r) => r.signal.aborted))
  assert.equal((await run({ method: 'p2bot.jobs', args: { session: 'x' } }, gateway, {})).ok, false)
  for (const m of ['workspace.rename', 'workspace.pinSession', 'workspace.archiveSession', 'job.kill']) assert.ok(ALLOW.has(m))
  assert.ok(ALLOW.has('workspace.create') && ALLOW.has('workspace.delete') && ALLOW.has('workspace.insertBefore') && !ALLOW.has('settings.update'))
  const made = []
  const g = { invoke: async (r) => { made.push(r.args.request.path); return {} } }
  await run({ method: 'workspace.create', args: { request: { path: '~/code/x' } } }, g, {})
  await run({ method: 'workspace.create', args: { request: { path: '/srv/y' } } }, g, {})
  assert.deepEqual(made, [os.homedir() + '/code/x', '/srv/y'])  // ~ is this Mac's
})

test('attachments: pictures inline, other files uploaded for a receipt; a permission switch is the desktop\'s own command', async () => {
  const seen = []
  const gateway = { invoke: async (r) => { seen.push(r); return r.namespace === 'fileUploads' ? { receiptId: 'rcpt-1' } : { result: { ok: true } } } }
  const files = { f1: Buffer.from('PNG'), f2: Buffer.from('hello') }
  const request = { requestId: 'r', sessionId: 'session-11111111-1111-1111-1111-111111111111', mode: 'queue', content: [{ type: 'text', text: '看看' }] }
  const got = await promptWith({ request, files: [{ id: 'f1', name: 'a.png', mime: 'image/png' }, { id: 'f2', name: 'b.txt', mime: 'text/plain' }] },
    gateway, {}, undefined, async (id) => files[id])
  assert.equal(got.ok, true)
  assert.deepEqual(seen[0].args, { agentId: request.sessionId, request: { data: Buffer.from('hello').toString('base64'), name: 'b.txt' } })
  assert.deepEqual(seen[1].args.request.content, [{ type: 'text', text: '看看' },
    { type: 'image', mediaType: 'image/png', data: Buffer.from('PNG').toString('base64'), name: 'a.png' }, { type: 'file', receiptId: 'rcpt-1' }])
  seen.length = 0
  assert.equal((await permission({ session: request.sessionId, preset: 'read-only' }, gateway, {})).ok, true)
  assert.equal(seen[0].args.line, '/permission read-only')
  assert.equal((await permission({ session: request.sessionId, preset: 'x; /model y' }, gateway, {})).ok, false)
})

test('workspace files, directory listings, binary base64 reads and turn change summaries/diffs', async () => {
  const seen = []
  const gateway = {
    invoke: async (r) => {
      seen.push(r)
      if (r.method === 'readBytes') {
        if (r.args.path === '/tmp/gone.png') throw new Error('no entry at "/tmp/gone.png"')
        return { absolutePath: '/w/a.png', bytes: 3, eof: true, data: new Uint8Array([1, 2, 3]) }
      }
      return { text: 'hi', lines: 1, eof: true }
    },
  }
  const wc = {
    summary: (s, seq) => (s === S && seq === 10 ? { turn: 1, cwd: '/w', files: [{ path: 'a.py', display: 'a.py', added: 2, deleted: 1 }], total: 1, added: 2, deleted: 1 } : undefined),
    diff: async (s, seq, i) => (s === S && seq === 10 && i === 0 ? { kind: 'text', path: 'a.py', display: 'a.py', hunks: [{ oldStart: 1, oldLines: 1, newStart: 1, newLines: 2, lines: ['-x', '+y', '+z'] }] } : undefined),
  }
  assert.equal((await run({ method: 'workspaceFiles.read', args: { workspaceFileScopeId: S, path: 'a.py', range: { offset: 1, limit: 50 } } }, gateway, {})).ok, true)
  assert.equal((await run({ method: 'workspaceFiles.list', args: { workspaceFileScopeId: S, path: '' } }, gateway, {})).ok, true)
  const bin = await run({ method: 'p2bot.file', args: { session: S, path: 'a.png' } }, gateway, {})
  assert.deepEqual(bin, { ok: true, value: { path: '/w/a.png', bytes: 3, eof: true, data: Buffer.from([1, 2, 3]).toString('base64') } })
  // when a transient /tmp image was removed after read_image, p2bot.file falls back to the durable attachment object
  const dshHome = fs.mkdtempSync(path.join(os.tmpdir(), 'dsh-'))
  process.env.DSH_HOME = dshHome
  const sha = 'a'.repeat(64)
  fs.mkdirSync(path.join(dshHome, 'attachments', 'v1', 'objects', 'aa'), { recursive: true })
  fs.writeFileSync(path.join(dshHome, 'attachments', 'v1', 'objects', 'aa', sha), Buffer.from([137, 80, 78, 71]))
  const fallback = await run({ method: 'p2bot.file', args: { session: S, path: '/tmp/gone.png', sha256: sha } }, gateway, {})
  assert.deepEqual(fallback, { ok: true, value: { path: '/tmp/gone.png', bytes: 4, eof: true, data: Buffer.from([137, 80, 78, 71]).toString('base64') } })
  // passing wc as the 5th argument to run() must not overwrite promptWith's file-fetcher default parameter
  const promptRes = await run({ method: 'p2bot.prompt', args: { request: { sessionId: S, content: [{ type: 'text', text: 'hi' }] }, files: [] } }, gateway, {}, undefined, wc)
  assert.equal(promptRes.ok, true)
  const sums = await run({ method: 'p2bot.changes', args: { session: S, seqs: [10, 20] } }, gateway, {}, undefined, wc)
  assert.deepEqual(sums.value, { 10: { turn: 1, files: [{ path: 'a.py', display: 'a.py', added: 2, deleted: 1 }], total: 1, added: 2, deleted: 1 } })
  const d = await run({ method: 'p2bot.changes', args: { session: S, seq: 10, index: 0 } }, gateway, {}, undefined, wc)
  assert.equal(d.value.hunks[0].lines.length, 3)
})
