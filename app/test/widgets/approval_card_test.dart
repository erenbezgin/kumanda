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

  Future<void> show(WidgetTester tester, {PermissionDecision? sent, bool enabled = true}) => tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: SingleChildScrollView(
          child: ApprovalCard(
            request: writeRequest(),
            sent: sent,
            enabled: enabled,
            now: () => now,
            onAnswer: (decision, note) => answers.add((decision, note)),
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
    expect(find.text('hello.txt'), findsOneWidget);
    expect(find.text('selam'), findsOneWidget); // the content to be written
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
}
