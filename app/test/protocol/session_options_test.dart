// Backends, models, IDEs and the git views, shaped like the bridge/SCHEMA.md examples.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/git_models.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';

import '../support/fake_bridge.dart';

Json decode(String text) => jsonDecode(text) as Json;

const geminiJson = r'''
{"id": "gemini", "title": "Gemini", "status": "available", "message": "Hazır", "defaultBackend": "antigravity",
 "backends": [
  {"id": "gemini-cli", "title": "Gemini CLI", "status": "not_logged_in", "message": "GEMINI_API_KEY yok",
   "models": [{"id": "gemini-3.8-flash", "name": "Gemini 3.8 Flash", "efforts": [], "defaultEffort": null}],
   "defaultModel": null, "modelsSource": "known"},
  {"id": "antigravity", "title": "Antigravity (agy)", "status": "available", "message": "Hazır",
   "models": [
     {"id": "gemini-4-neon", "name": "Gemini 4 Neon", "description": "", "efforts": ["low", "medium", "high", "xhigh"],
      "defaultEffort": "high"},
     {"id": "gemini-3.8-flash", "name": "Gemini 3.8 Flash", "efforts": ["low", "medium", "high"], "defaultEffort": "high"}],
   "defaultModel": null, "modelsSource": "cli"}]}
''';

void main() {
  test('agents carry backends with models and efforts', () {
    final gemini = AgentInfo.fromJson(decode(geminiJson))!;
    expect(gemini.backends.map((b) => b.id), ['gemini-cli', 'antigravity']);
    final agy = gemini.backend()!;
    expect(agy.id, 'antigravity');
    expect(agy.modelsFromCli, isTrue);
    expect(agy.model('gemini-4-neon')!.efforts, ['low', 'medium', 'high', 'xhigh']);
    expect(agy.effortsFor('gemini-4-neon'), ['low', 'medium', 'high', 'xhigh']);
    // Default model: only the efforts every model takes.
    expect(agy.effortsFor(null), ['low', 'medium', 'high']);
    final cli = gemini.backend('gemini-cli')!;
    expect(cli.isAvailable, isFalse);
    expect(cli.effortsFor(null), isEmpty);
    expect(gemini.backend('nope'), isNull);
  });

  test('an agent from an older bridge has no backends', () {
    final claude = AgentInfo.fromJson(decode('{"id": "claude", "title": "Claude Code", "status": "available"}'))!;
    expect(claude.backends, isEmpty);
    expect(claude.backend(), isNull);
  });

  test('sessions and session_state carry backend, model and effort', () {
    final info = SessionInfo.fromJson(decode(
      '{"sessionId": "s", "agent": "gemini", "cwd": "C:/p", "state": "idle", '
      '"backend": "antigravity", "model": "gemini-4-neon", "effort": "high"}',
    ));
    expect((info.backend, info.model, info.effort), ('antigravity', 'gemini-4-neon', 'high'));
    final update = SessionUpdate.fromJson(decode(
      '{"sessionUpdate": "session_state", "state": "idle", "agent": "gemini", "cwd": "C:/p", '
      '"backend": "antigravity", "model": "m", "effort": "low"}',
    )) as SessionStateChanged;
    expect((update.backend, update.model, update.effort), ('antigravity', 'm', 'low'));
  });

  test('git status, log and diff', () {
    final status = GitStatus.fromJson(decode(r'''
{"root": "C:\\p", "branch": "main", "head": "5cf049127b00", "upstream": "origin/main", "ahead": 2, "behind": 0,
 "files": [{"path": "a.txt", "oldPath": null, "index": ".", "worktree": "M", "kind": "modified",
            "additions": 3, "deletions": 1, "binary": false},
           {"path": "n.txt", "index": "?", "worktree": "?", "kind": "untracked", "additions": 2}],
 "truncated": false, "clean": false}'''));
    expect(status.files.map((f) => f.kind), ['modified', 'untracked']);
    expect(status.files.first.staged, isFalse);
    expect(status.ahead, 2);
    final log = GitLogPage.fromJson(decode('''
{"commits": [{"hash": "5cf049127b001d31", "shortHash": "5cf0491", "author": "Eren",
  "authoredAt": "2026-11-30T06:55:35+03:00", "committedAt": "2026-11-30T06:55:35+03:00",
  "parents": ["ffe9"], "subject": "feat: x", "files": 6, "additions": 240, "deletions": 2,
  "sessions": [{"sessionId": "sess_1", "agent": "codex"}]}], "hasMore": true}'''));
    final commit = log.commits.single;
    expect(commit.committedAt, DateTime.utc(2026, 11, 30, 3, 55, 35));
    expect(commit.sessions.single.agent, 'codex');
    expect(log.hasMore, isTrue);
    final diff = GitDiff.fromJson(decode('''
{"commit": null, "truncated": true, "files": [
  {"path": "b.txt", "oldPath": "a.txt", "status": "renamed", "additions": 1, "deletions": 1, "binary": false,
   "patch": "@@ -1 +1 @@\\n-a\\n+b", "truncated": false},
  {"path": "big.txt", "status": "modified", "patch": null, "truncated": true}]}'''));
    expect(diff.files.first.oldPath, 'a.txt');
    expect(diff.files.last.patch, isNull);
    expect(diff.truncated, isTrue);
  });

  test('diff lines are numbered from the hunk headers', () {
    final lines = parseDiffLines('@@ -10,3 +10,4 @@ class A\n bir\n-iki\n+IKI\n+yeni\n üç\n\\ No newline at end of file');
    expect(lines.map((l) => l.kind), [
      DiffLineKind.hunk, DiffLineKind.context, DiffLineKind.removed, DiffLineKind.added, DiffLineKind.added,
      DiffLineKind.context, DiffLineKind.note,
    ]);
    expect([for (final l in lines) (l.oldLine, l.newLine)], [
      (null, null), (10, 10), (11, null), (null, 11), (null, 12), (12, 13), (null, null),
    ]);
    expect(lines[2].text, 'iki');
  });

  test('client sends session options and the new methods', () async {
    final bridge = FakeBridge();
    final client = BridgeClient(connector: bridge.connect, backoff: const [Duration.zero]);
    addTearDown(client.dispose);
    client.connect(pairing);
    await settle();
    final socket = bridge.sockets.last..welcome();
    await settle();

    final created = client.newSession(cwd: 'C:/p', agent: 'gemini', backend: 'antigravity', model: 'm', effort: 'low');
    await settle();
    final request = socket.lastRequest('session/new');
    expect(request['params'], {'cwd': 'C:/p', 'agent': 'gemini', 'backend': 'antigravity', 'model': 'm', 'effort': 'low'});
    socket.reply(request, {'sessionId': 'sess_1', 'cwd': r'C:\p', 'backend': 'antigravity', 'model': 'm', 'effort': 'low'});
    expect((await created).backend, 'antigravity');

    final plain = client.newSession(cwd: 'C:/p', agent: 'claude');
    await settle();
    expect(socket.lastRequest('session/new')['params'], {'cwd': 'C:/p', 'agent': 'claude'});
    socket.reply(socket.lastRequest('session/new'), {'sessionId': 'sess_2', 'cwd': 'C:/p'});
    await plain;

    final opened = client.openInIde('C:/p', 'vscode');
    await settle();
    expect(socket.lastRequest('ide/open')['params'], {'path': 'C:/p', 'ide': 'vscode'});
    socket.reply(socket.lastRequest('ide/open'), {'ide': 'vscode', 'path': 'C:/p'});
    await opened;

    final diff = client.gitDiff('C:/p', commit: 'abc1234');
    await settle();
    expect(socket.lastRequest('git/diff')['params'], {'path': 'C:/p', 'commit': 'abc1234'});
    socket.reply(socket.lastRequest('git/diff'), {'files': [], 'commit': null, 'truncated': false});
    expect((await diff).files, isEmpty);

    final log = client.gitLog('C:/p', limit: 20, skip: 20);
    await settle();
    expect(socket.lastRequest('git/log')['params'], {'path': 'C:/p', 'limit': 20, 'skip': 20});
    socket.reply(socket.lastRequest('git/log'), {'commits': [], 'hasMore': false});
    await log;

    final agents = client.listAgents();
    await settle();
    socket.reply(socket.lastRequest('agents/list'), {
      'agents': [decode(geminiJson)],
      'ides': [{'id': 'vscode', 'title': 'VS Code'}],
    });
    final listing = await agents;
    expect(listing.agents.single.backends, hasLength(2));
    expect(listing.ides.single.title, 'VS Code');
  });
}
