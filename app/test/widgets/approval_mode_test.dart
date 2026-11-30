import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/git_models.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/timeline.dart';
import 'package:kumanda/ui/widgets/approval_mode.dart';
import 'package:kumanda/ui/widgets/edit_preview.dart';
import 'package:kumanda/ui/widgets/timeline_tiles.dart';

Json decode(String text) => jsonDecode(text) as Json;

void main() {
  group('edit previews', () {
    test('line diff keeps common lines and marks the changes', () {
      final lines = lineDiff('bir\niki\nüç', 'bir\nIKI\nüç\ndört');
      expect([for (final l in lines) (l.kind, l.text)], [
        (DiffLineKind.context, 'bir'),
        (DiffLineKind.removed, 'iki'),
        (DiffLineKind.added, 'IKI'),
        (DiffLineKind.context, 'üç'),
        (DiffLineKind.added, 'dört'),
      ]);
      expect(lineDiff(null, 'a\nb').every((l) => l.kind == DiffLineKind.added), isTrue);
    });

    ToolCall call(String json) => ToolCall.fromJson(decode(json));

    test('every agent shape becomes a preview', () {
      final claude = editPreviews(call(
        '{"toolCallId": "t", "kind": "edit", "toolName": "Edit", '
        '"rawInput": {"file_path": "C:/p/a.py", "old_string": "x = 1", "new_string": "x = 2"}}',
      ));
      expect(claude.single.path, 'C:/p/a.py');
      expect(claude.single.lines.map((l) => l.kind), [DiffLineKind.removed, DiffLineKind.added]);
      final write = editPreviews(call(
        '{"toolCallId": "t", "kind": "edit", "toolName": "Write", "rawInput": {"file_path": "n.txt", "content": "a"}}',
      ));
      expect(write.single.lines.single.kind, DiffLineKind.added);
      final codex = editPreviews(call(
        '{"toolCallId": "t", "kind": "edit", "toolName": "Edit", "rawInput": {"changes": ['
        '{"path": "a.py", "kind": "update", "diff": "--- a/a.py\\n+++ b/a.py\\n@@ -1 +1 @@\\n-old\\n+new"}]}}',
      ));
      expect(codex.single.lines.map((l) => l.kind), [DiffLineKind.hunk, DiffLineKind.removed, DiffLineKind.added]);
      final agy = editPreviews(call(
        '{"toolCallId": "t", "kind": "edit", "toolName": "edit_file", "rawInput": {"Path": "a.py", "Target": "o"}, '
        '"content": [{"type": "diff", "path": "a.py", "oldText": "o", "newText": "n"}]}',
      ));
      expect(agy.single.lines.map((l) => l.text), ['o', 'n']);
      final shell = editPreviews(call('{"toolCallId": "t", "kind": "execute", "rawInput": {"command": "ls"}}'));
      expect(shell, isEmpty);
    });
  });

  group('mode strip', () {
    testWidgets('ask mode is a quiet line that opens the chooser', (tester) async {
      var opened = 0;
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: ApprovalModeStrip(mode: ApprovalModeInfo.none, onChange: () => opened++, onBackToAsk: () {}),
        ),
      ));
      expect(find.text('${S.approvalModeTitle}: ${S.approvalModeName('ask')}'), findsOneWidget);
      expect(find.byKey(ApprovalModeStrip.backToAskKey), findsNothing);
      await tester.tap(find.byKey(const ValueKey('approval-mode-strip')));
      expect(opened, 1);
    });

    testWidgets('an automatic mode shows time left and goes back to ask in one tap', (tester) async {
      var back = 0;
      final now = DateTime.utc(2026, 11, 30, 12);
      await tester.pumpWidget(MaterialApp(
        home: Scaffold(
          body: ApprovalModeStrip(
            mode: ApprovalModeInfo(mode: 'edits', duration: '30m', expiresAt: now.add(const Duration(minutes: 24))),
            onChange: () {},
            onBackToAsk: () => back++,
            now: () => now,
          ),
        ),
      ));
      expect(find.text(S.modeStrip('edits', '30m', S.minutesLeft(24))), findsOneWidget);
      await tester.tap(find.byKey(ApprovalModeStrip.backToAskKey));
      expect(back, 1);
    });
  });

  testWidgets('the chooser offers only allowed modes and returns mode and duration', (tester) async {
    ModeChoice? result;
    await tester.pumpWidget(MaterialApp(
      home: Builder(
        builder: (context) => Scaffold(
          body: TextButton(
            onPressed: () async => result = await showModalBottomSheet<ModeChoice>(
              context: context,
              isScrollControlled: true,
              builder: (_) => const ApprovalModeSheet(agent: 'codex', allowed: ['ask', 'edits'], current: ApprovalModeInfo.none),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.text(S.codexNoAll), findsOneWidget);
    expect(tester.widget<ListTile>(find.byKey(const ValueKey('mode-all'))).enabled, isFalse);
    await tester.tap(find.byKey(const ValueKey('mode-edits')));
    await tester.pumpAndSettle();
    await tester.tap(find.text(S.approvalDuration('30m')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('apply-mode')));
    await tester.pumpAndSettle();
    expect(result, (mode: 'edits', duration: '30m'));
  });

  testWidgets('automatic decisions carry their own badge in the timeline', (tester) async {
    final item = ToolCallItem(
      3,
      DateTime.utc(2026),
      call: const ToolCall(toolCallId: 't', title: 'Write a.py', kind: ToolKind.edit, status: ToolCallStatus.completed),
      status: ToolCallStatus.completed,
      resolution: const PermissionResolved(
        permissionId: 'p',
        optionId: 'allow',
        decidedBy: 'auto:edits_in_folder',
        reason: 'oturum klasöründe dosya düzenlemesi',
      ),
    );
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: ToolCallTile(item: item))));
    expect(find.byKey(const ValueKey('auto-decision')), findsOneWidget);
    expect(find.text(S.autoBadge), findsOneWidget);
    expect(find.text(S.autoDecision('oturum klasöründe dosya düzenlemesi')), findsOneWidget);
  });

  test('approval_mode updates become notices and session info', () {
    final update = SessionUpdate.fromJson(decode(
      '{"sessionUpdate": "approval_mode", "mode": "all", "duration": "turn", "expiresAt": null, "reason": "client"}',
    ));
    expect(update, isA<ApprovalModeChanged>());
    final info = SessionInfo.fromJson(decode(
      '{"sessionId": "s", "approvalMode": {"mode": "edits", "duration": "30m", "expiresAt": "2026-11-30T12:30:00.000Z"}}',
    ));
    expect(info.approvalMode.isAuto, isTrue);
    expect(info.approvalMode.expiresAt, DateTime.utc(2026, 11, 30, 12, 30));
    final agent = AgentInfo.fromJson(decode('{"id": "codex", "status": "available", "approvalModes": ["ask", "edits"]}'))!;
    expect(agent.approvalModes, ['ask', 'edits']);
    expect(AgentInfo.fromJson(decode('{"id": "x"}'))!.approvalModes, ['ask']);
    final request = PermissionRequest.fromRpc('p', decode(
      '{"sessionId": "s", "toolCall": {"toolCallId": "t"}, "autoApproval": {"rule": "secret_file", "reason": "gizli"}}',
    ));
    expect(request.autoBlockedReason, 'gizli');
  });
}
