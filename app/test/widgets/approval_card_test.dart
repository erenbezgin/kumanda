import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/ui/widgets/approval_card.dart';

final expiresAt = DateTime.utc(2026, 11, 29, 15, 28, 7);

PermissionRequest writeRequest() => PermissionRequest.fromRpc('perm_7a36', {
  'sessionId': 'sess_3f',
  'permissionId': 'perm_7a36',
  'toolCall': {
    'toolCallId': 'toolu_01',
    'toolName': 'Write',
    'title': r'Write C:\projeler\app\hello.txt',
    'kind': 'edit',
    'status': 'pending',
    'rawInput': {'file_path': r'C:\projeler\app\hello.txt', 'content': 'selam'},
  },
  'expiresAt': expiresAt.toIso8601String(),
  'displayName': 'Write',
  'description': 'hello.txt',
});

void main() {
  late DateTime now;
  late List<(PermissionDecision, String?)> answers;

  setUp(() {
    now = expiresAt.subtract(const Duration(minutes: 10));
    answers = [];
  });

  Future<void> show(
    WidgetTester tester, {
    PermissionDecision? sent,
    bool enabled = true,
    PermissionRequest? request,
    double height = 700,
  }) => tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: Align(
          alignment: Alignment.bottomCenter,
          child: ConstrainedBox(
            constraints: BoxConstraints(maxHeight: height),
            child: ApprovalCard(
              request: request ?? writeRequest(),
              sent: sent,
              enabled: enabled,
              now: () => now,
              onAnswer: (decision, note) => answers.add((decision, note)),
            ),
          ),
        ),
      ),
    ),
  );

  bool isEnabled(WidgetTester tester, Key key) => tester.widget<ButtonStyleButton>(find.byKey(key)).enabled;

  testWidgets('shows the tool, what it will do and the time left', (tester) async {
    await show(tester);
    expect(find.text(S.approvalNeeded), findsOneWidget);
    expect(find.text('Write'), findsOneWidget);
    expect(find.text(r'Write C:\projeler\app\hello.txt'), findsOneWidget);
    expect(find.text('hello.txt'), findsNWidgets(2)); // the description and the diff's file name
    expect(find.text('+ selam'), findsOneWidget); // the content to be written, as an added line
    expect(find.text('10:00'), findsOneWidget);
    for (final label in [S.approve, S.deny, S.denyAndStop]) {
      expect(find.text(label), findsOneWidget);
    }
  });

  testWidgets('the countdown ticks every second and turns into "expired"', (tester) async {
    await show(tester);
    now = now.add(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('9:59'), findsOneWidget);

    now = expiresAt.add(const Duration(seconds: 1));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text(S.expired), findsWidgets);
    expect(isEnabled(tester, ApprovalCard.allowKey), isFalse);
    expect(isEnabled(tester, ApprovalCard.denyKey), isFalse);
    expect(isEnabled(tester, ApprovalCard.denyAndStopKey), isFalse);
  });

  testWidgets('Onayla allows without a note, even if one was typed', (tester) async {
    await show(tester);
    await tester.enterText(find.byKey(ApprovalCard.noteKey), 'önemsiz');
    await tester.tap(find.byKey(ApprovalCard.allowKey));
    expect(answers, [(PermissionDecision.allow, null)]);
  });

  testWidgets('Reddet sends the typed note', (tester) async {
    await show(tester);
    await tester.enterText(find.byKey(ApprovalCard.noteKey), '  Önce testleri çalıştır.  ');
    await tester.tap(find.byKey(ApprovalCard.denyKey));
    expect(answers, [(PermissionDecision.deny, 'Önce testleri çalıştır.')]);
  });

  testWidgets('Reddet without a note, and Reddet ve durdur', (tester) async {
    await show(tester);
    await tester.tap(find.byKey(ApprovalCard.denyKey));
    await tester.tap(find.byKey(ApprovalCard.denyAndStopKey));
    expect(answers, [(PermissionDecision.deny, null), (PermissionDecision.denyAndStop, null)]);
  });

  testWidgets('a sent answer locks the card until the bridge confirms it', (tester) async {
    await show(tester, sent: PermissionDecision.deny);
    expect(find.text(S.answerSent('deny')), findsOneWidget);
    expect(isEnabled(tester, ApprovalCard.allowKey), isFalse);
    await tester.tap(find.byKey(ApprovalCard.denyKey));
    expect(answers, isEmpty);
  });

  testWidgets('without a connection the buttons are disabled and say why', (tester) async {
    await show(tester, enabled: false);
    expect(find.text(S.answerNeedsConnection), findsOneWidget);
    expect(isEnabled(tester, ApprovalCard.denyAndStopKey), isFalse);
  });

  testWidgets('the last minute is shown as urgent', (tester) async {
    now = expiresAt.subtract(const Duration(seconds: 42));
    await show(tester);
    final text = tester.widget<Text>(find.text('0:42'));
    expect(text.style?.color, Theme.of(tester.element(find.text('0:42'))).colorScheme.error);
  });

  testWidgets('an agy edit shows a diff like the other agents, not its raw input', (tester) async {
    await show(tester, request: agyEdit());
    expect(find.text('- eski'), findsOneWidget);
    expect(find.text('+ yeni'), findsOneWidget);
    expect(find.text('  bir'), findsOneWidget);
    expect(find.textContaining('Replacement'), findsNothing);
  });

  testWidgets('with long content the answers stay on screen and the middle scrolls', (tester) async {
    final long = PermissionRequest.fromRpc('perm_long', {
      'sessionId': 'sess_3f',
      'permissionId': 'perm_long',
      'toolCall': {
        'toolCallId': 't',
        'toolName': 'Bash',
        'title': 'Bash: long script',
        'kind': 'execute',
        'rawInput': {'command': List.generate(200, (i) => 'echo satır $i').join('\n')},
      },
      'expiresAt': expiresAt.toIso8601String(),
    });
    await show(tester, request: long, height: 320);
    final screen = tester.getRect(find.byType(Scaffold));
    for (final key in [ApprovalCard.allowKey, ApprovalCard.denyKey, ApprovalCard.denyAndStopKey]) {
      expect(screen.contains(tester.getCenter(find.byKey(key))), isTrue, reason: '$key is off screen');
    }
    await tester.tap(find.byKey(ApprovalCard.allowKey));
    expect(answers, [(PermissionDecision.allow, null)]);
    expect(find.byKey(ApprovalCard.contentKey), findsOneWidget);
  });

  testWidgets("agy's command shows as the command, not its JSON input", (tester) async {
    final command = PermissionRequest.fromRpc('perm_cmd', {
      'sessionId': 's',
      'toolCall': {
        'toolCallId': 'c',
        'toolName': 'run_command',
        'title': 'Get-ChildItem',
        'kind': 'execute',
        'rawInput': {'CommandLine': 'Get-ChildItem -Recurse', 'WaitMsBeforeAsync': 5000},
      },
      'expiresAt': expiresAt.toIso8601String(),
    });
    await show(tester, request: command);
    expect(find.text('Get-ChildItem -Recurse'), findsOneWidget);
    expect(find.textContaining('WaitMsBeforeAsync'), findsNothing);
  });

  testWidgets('says why an approval mode did not approve it', (tester) async {
    await show(tester, request: agyEdit(blocked: 'gizli bir dosya'));
    expect(find.text(S.autoBlocked('gizli bir dosya')), findsOneWidget);
  });
}

PermissionRequest agyEdit({String? blocked}) => PermissionRequest.fromRpc('perm_agy', {
  'sessionId': 'sess_3f',
  'permissionId': 'perm_agy',
  'toolCall': {
    'toolCallId': 'call_1',
    'toolName': 'edit_file',
    'title': 'File app.py',
    'kind': 'edit',
    'status': 'pending',
    'rawInput': {'Path': r'C:\p\app.py', 'Target': 'eski', 'Replacement': 'yeni'},
    'content': [
      {'type': 'diff', 'path': r'C:\p\app.py', 'oldText': 'bir\neski\nüç', 'newText': 'bir\nyeni\nüç'},
    ],
  },
  'expiresAt': expiresAt.toIso8601String(),
  if (blocked != null) 'autoApproval': {'rule': 'secret_file', 'reason': blocked},
});
