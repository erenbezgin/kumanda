// The JSON below is taken from the examples in bridge/SCHEMA.md, so these
// tests fail if the app and the documented protocol drift apart.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';

Json decode(String text) => jsonDecode(text) as Json;

SessionUpdate parseUpdate(String update) => SessionNotification.fromJson(
  decode('{"sessionId": "sess_3f", "seq": 58, "ts": "2026-11-29T15:18:04.511Z", "update": $update}'),
).update;

void main() {
  test('initialize result (SCHEMA §2)', () {
    final result = InitializeResult.fromJson(
      decode(r'''
{
  "protocolVersion": 1,
  "agentInfo": {"name": "kumanda-bridge", "title": "kumanda bridge", "version": "0.1.0"},
  "agents": ["claude"],
  "sessions": [
    {"sessionId": "sess_3f", "agent": "claude", "cwd": "C:\\projeler\\app", "state": "idle",
     "createdAt": "2026-11-29T15:17:53.112Z", "closedAt": null, "closeReason": null,
     "agentSessionId": "64836f99"}
  ],
  "latestSeq": 57,
  "replay": {"count": 16, "truncated": false},
  "pendingPermissions": 1,
  "permissionTimeoutSeconds": 600
}'''),
    );
    expect(result.protocolVersion, 1);
    expect(result.bridgeVersion, '0.1.0');
    expect(result.agents.single.id, 'claude');
    expect(result.agents.single.isAvailable, isTrue); // older bridges send bare ids
    expect(result.latestSeq, 57);
    expect(result.replayCount, 16);
    expect(result.replayTruncated, isFalse);
    expect(result.pendingPermissions, 1);
    expect(result.permissionTimeout, const Duration(minutes: 10));
    expect(result.atPc, isFalse);
    final session = result.sessions.single;
    expect(session.sessionId, 'sess_3f');
    expect(session.cwd, r'C:\projeler\app');
    expect(session.state, SessionState.idle);
    expect(session.isOpen, isTrue);
    expect(session.createdAt, DateTime.utc(2026, 11, 29, 15, 17, 53, 112));
    expect(session.closedAt, isNull);
    expect(session.verification.defined, isFalse);
  });

  test('initialize presence and session verification.defined', () {
    final result = InitializeResult.fromJson(
      decode('''
{
  "presence": {"atPc": true},
  "sessions": [
    {"sessionId": "a", "verification": {"defined": true}},
    {"sessionId": "b", "verification": {"defined": false}},
    {"sessionId": "c"}
  ]
}'''),
    );
    expect(result.atPc, isTrue);
    expect(result.sessions.map((s) => s.verification.defined), [true, false, false]);
  });

  test('verification update parses known and unknown states (SCHEMA §4.1)', () {
    final cases = [
      ('running', VerificationState.running),
      ('passed', VerificationState.passed),
      ('failed', VerificationState.failed),
      ('timeout', VerificationState.timeout),
      ('cancelled', VerificationState.cancelled),
      ('error', VerificationState.error),
      ('something_new', VerificationState.unknown),
    ];
    for (final (raw, expected) in cases) {
      final update = parseUpdate(
        '{"sessionUpdate": "verification", "state": "$raw", "command": "pytest", '
        '"exitCode": ${raw == 'failed' ? 2 : 'null'}, "durationMs": 1234, "tail": "out"}',
      ) as VerificationUpdate;
      expect(update.state, expected, reason: raw);
      expect(update.command, 'pytest');
      expect(update.durationMs, 1234);
      expect(update.tail, 'out');
      expect(update.exitCode, raw == 'failed' ? 2 : isNull);
    }
  });

  test('agent statuses (SCHEMA §2)', () {
    final result = InitializeResult.fromJson(
      decode('''
{"agents": [
  {"id": "claude", "title": "Claude Code", "status": "available", "message": "Hazır"},
  {"id": "codex", "title": "Codex", "status": "not_installed", "message": "Codex bulunamadı."},
  {"id": "gemini", "title": "Gemini CLI", "status": "not_logged_in", "message": "GEMINI_API_KEY ayarlanmamış."},
  {"id": "agy", "title": "Antigravity", "status": "someday"},
  {"title": "no id"}
]}'''),
    );
    expect(result.agents.map((a) => a.id), ['claude', 'codex', 'gemini', 'agy']);
    expect(result.agents.map((a) => a.availability), [
      AgentAvailability.available,
      AgentAvailability.notInstalled,
      AgentAvailability.notLoggedIn,
      AgentAvailability.unknown,
    ]);
    expect(result.agents[1].title, 'Codex');
    expect(result.agents[2].message, 'GEMINI_API_KEY ayarlanmamış.');
    expect(result.agents[2].isAvailable, isFalse);
  });

  group('session/update (SCHEMA §4.1)', () {
    test('envelope: sessionId, seq and ts', () {
      final notification = SessionNotification.fromJson(
        decode(
          '{"sessionId": "sess_3f", "seq": 58, "ts": "2026-11-29T15:18:04.511Z",'
          ' "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "merhaba"}}}',
        ),
      );
      expect(notification.sessionId, 'sess_3f');
      expect(notification.seq, 58);
      expect(notification.ts, DateTime.utc(2026, 11, 29, 15, 18, 4, 511));
      expect((notification.update as AgentMessageChunk).text, 'merhaba');
    });

    test('a notification without seq is rejected', () {
      expect(
        () => SessionNotification.fromJson(
          decode('{"sessionId": "s", "update": {"sessionUpdate": "agent_error", "message": "x"}}'),
        ),
        throwsFormatException,
      );
    });

    test('message and thought chunks', () {
      expect(
        (parseUpdate('{"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "selam"}}')
                as UserMessageChunk)
            .text,
        'selam',
      );
      expect(
        (parseUpdate('{"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hmm"}}')
                as AgentThoughtChunk)
            .text,
        'hmm',
      );
      expect(
        (parseUpdate('{"sessionUpdate": "agent_message_chunk", "content": {"type": "image", "data": "..."}}')
                as AgentMessageChunk)
            .text,
        '[image]',
      );
    });

    test('tool_call', () {
      final update =
          parseUpdate(r'''
{"sessionUpdate": "tool_call", "toolCallId": "toolu_01", "title": "Write C:\\projeler\\app\\hello.txt",
 "kind": "edit", "status": "pending", "rawInput": {"file_path": "C:\\projeler\\app\\hello.txt", "content": "selam"},
 "locations": [{"path": "C:\\projeler\\app\\hello.txt"}], "toolName": "Write", "parentToolCallId": "toolu_00"}''')
              as ToolCallStarted;
      final call = update.toolCall;
      expect(call.toolCallId, 'toolu_01');
      expect(call.name, 'Write');
      expect(call.kind, ToolKind.edit);
      expect(call.status, ToolCallStatus.pending);
      expect(call.rawInput['content'], 'selam');
      expect(call.locations, [r'C:\projeler\app\hello.txt']);
      expect(call.parentToolCallId, 'toolu_00');
    });

    test('tool_call_update with ACP tool call content', () {
      final update =
          parseUpdate('''
{"sessionUpdate": "tool_call_update", "toolCallId": "toolu_01", "status": "failed",
 "content": [{"type": "content", "content": {"type": "text", "text": "The user denied this tool call"}}]}''')
              as ToolCallProgress;
      expect(update.toolCallId, 'toolu_01');
      expect(update.status, ToolCallStatus.failed);
      expect(update.output, 'The user denied this tool call');
    });

    test('tool_call_update without status or content', () {
      final update = parseUpdate('{"sessionUpdate": "tool_call_update", "toolCallId": "t"}') as ToolCallProgress;
      expect(update.status, isNull);
      expect(update.output, isNull);
    });

    test('unknown tool kinds fall back to other', () {
      final update =
          parseUpdate('{"sessionUpdate": "tool_call", "toolCallId": "t", "title": "x", "kind": "teleport"}')
              as ToolCallStarted;
      expect(update.toolCall.kind, ToolKind.other);
    });

    test('session_state', () {
      final update =
          parseUpdate(
                '{"sessionUpdate": "session_state", "state": "closed", "reason": "bridge_restart", "message": "x"}',
              )
              as SessionStateChanged;
      expect(update.state, SessionState.closed);
      expect(update.reason, 'bridge_restart');
      final started =
          parseUpdate(
                r'{"sessionUpdate": "session_state", "state": "idle", "agent": "claude", "cwd": "C:\\projeler\\app"}',
              )
              as SessionStateChanged;
      expect(started.agent, 'claude');
      expect(started.cwd, r'C:\projeler\app');
    });

    test('turn_end', () {
      final end =
          parseUpdate('''
{"sessionUpdate": "turn_end", "status": "cancelled_by_user", "stopReason": "cancelled", "isError": false,
 "subtype": "error_during_execution", "terminalReason": "aborted_tools", "durationMs": 1500, "numTurns": 2,
 "costUsd": 0.08}''')
              as TurnEnded;
      expect(end.status, TurnStatus.cancelledByUser);
      expect(end.stopReason, 'cancelled');
      expect(end.isError, isFalse);
      expect(end.durationMs, 1500);
      expect(end.costUsd, 0.08);
      final failed =
          parseUpdate(
                '{"sessionUpdate": "turn_end", "status": "error", "stopReason": null, "errorMessage": "boom"}',
              )
              as TurnEnded;
      expect(failed.status, TurnStatus.error);
      expect(failed.isError, isTrue);
      expect(failed.errorMessage, 'boom');
    });

    test('permission_requested and permission_resolved', () {
      final requested =
          parseUpdate('''
{"sessionUpdate": "permission_requested", "permissionId": "perm_7a",
 "toolCall": {"toolCallId": "toolu_01", "toolName": "Write", "title": "Write hello.txt", "kind": "edit"},
 "expiresAt": "2026-11-29T15:28:07.000Z"}''')
              as PermissionRequested;
      expect(requested.permissionId, 'perm_7a');
      expect(requested.toolCall.toolCallId, 'toolu_01');
      expect(requested.expiresAt, DateTime.utc(2026, 11, 29, 15, 28, 7));

      final resolved =
          parseUpdate('''
{"sessionUpdate": "permission_resolved", "permissionId": "perm_7a", "toolCallId": "toolu_01",
 "optionId": "deny", "decidedBy": "client", "note": "Önce testleri çalıştır."}''')
              as PermissionResolved;
      expect(resolved.decision, PermissionDecision.deny);
      expect(resolved.decidedBy, 'client');
      expect(resolved.note, 'Önce testleri çalıştır.');
    });

    test('agent_error and unknown kinds', () {
      expect((parseUpdate('{"sessionUpdate": "agent_error", "message": "crash"}') as AgentError).message, 'crash');
      final unknown = parseUpdate('{"sessionUpdate": "plan", "entries": []}') as UnknownUpdate;
      expect(unknown.kind, 'plan');
    });
  });

  group('session/request_permission (SCHEMA §4.2)', () {
    const example = r'''
{"sessionId": "sess_3f", "permissionId": "perm_7a36",
 "toolCall": {"toolCallId": "toolu_01", "toolName": "Write", "title": "Write C:\\projeler\\app\\hello.txt",
              "kind": "edit", "status": "pending",
              "rawInput": {"file_path": "C:\\projeler\\app\\hello.txt", "content": "selam"},
              "locations": [{"path": "C:\\projeler\\app\\hello.txt"}]},
 "options": [
   {"optionId": "allow", "name": "Allow", "kind": "allow_once"},
   {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
   {"optionId": "deny_and_stop", "name": "Deny and stop", "kind": "reject_once"}],
 "expiresAt": "2026-11-29T15:28:07.000Z",
 "displayName": "Write",
 "description": "hello.txt"}''';

    test('parses every field', () {
      final request = PermissionRequest.fromRpc('perm_7a36', decode(example));
      expect(request.rpcId, 'perm_7a36');
      expect(request.sessionId, 'sess_3f');
      expect(request.permissionId, 'perm_7a36');
      expect(request.toolCall.kind, ToolKind.edit);
      expect(request.options.map((o) => o.optionId), ['allow', 'deny', 'deny_and_stop']);
      expect(request.expiresAt, DateTime.utc(2026, 11, 29, 15, 28, 7));
      expect(request.toolLabel, 'Write');
      expect(request.description, 'hello.txt');
    });

    test('answers have the documented shape (SCHEMA §3)', () {
      expect(permissionAnswer(PermissionDecision.deny, note: '  Önce testleri çalıştır. '), {
        'outcome': {'outcome': 'selected', 'optionId': 'deny'},
        'message': 'Önce testleri çalıştır.',
      });
      expect(permissionAnswer(PermissionDecision.allow), {
        'outcome': {'outcome': 'selected', 'optionId': 'allow'},
      });
      expect(permissionAnswer(PermissionDecision.denyAndStop, note: '   '), {
        'outcome': {'outcome': 'selected', 'optionId': 'deny_and_stop'},
      });
    });

    test('a request without a toolCall is rejected', () {
      expect(() => PermissionRequest.fromRpc('p', decode('{"sessionId": "s"}')), throwsFormatException);
    });
  });

  group('method results', () {
    test('session/new and session/prompt', () {
      final created = NewSessionResult.fromJson(decode(r'{"sessionId": "sess_3f", "cwd": "C:\\projeler\\app"}'));
      expect(created.sessionId, 'sess_3f');
      final prompt = PromptResult.fromJson(decode('{"stopReason": "end_turn", "status": "completed"}'));
      expect(prompt.status, TurnStatus.completed);
      expect(prompt.stopReason, 'end_turn');
    });

    test('folders/list', () {
      final roots = FolderListing.fromJson(
        decode(r'{"path": null, "parent": null, "folders": [{"name": "projeler", "path": "C:\\projeler"}]}'),
      );
      expect(roots.isRootList, isTrue);
      expect(roots.folders.single.path, r'C:\projeler');
      final listing = FolderListing.fromJson(
        decode(
          r'{"path": "C:\\projeler", "parent": null, "folders": [{"name": "app", "path": "C:\\projeler\\app"}],'
          r' "truncated": true}',
        ),
      );
      expect(listing.isRootList, isFalse);
      expect(listing.folders.single.name, 'app');
      expect(listing.truncated, isTrue);
    });

    test('session/history', () {
      final page = SessionHistoryPage.fromJson(
        decode('''
{"events": [{"sessionId": "s", "seq": 3, "ts": "2026-11-29T15:18:04.511Z",
             "update": {"sessionUpdate": "session_state", "state": "idle"}}],
 "hasMore": true}'''),
      );
      expect(page.hasMore, isTrue);
      expect(page.events.single.seq, 3);
    });
  });
}
