import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/session_choices.dart';
import 'package:kumanda/ui/widgets/session_options.dart';

import '../state/session_choices_test.dart' show gemini;

void main() {
  Future<List<Object?>> pump(WidgetTester tester, SessionChoice choice, {List<IdeInfo> ides = const []}) async {
    final changes = <Object?>[];
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: SingleChildScrollView(
          child: SessionOptionsForm(
            agent: gemini(),
            choice: choice,
            ides: ides,
            startIde: null,
            onChanged: changes.add,
            onStartIdeChanged: (ide) => changes.add('ide:$ide'),
          ),
        ),
      ),
    ));
    return changes;
  }

  testWidgets('switching the CLI starts from its defaults', (tester) async {
    final changes = await pump(tester, const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'low'));
    await tester.tap(find.byKey(const ValueKey('backend-gemini-cli')));
    expect(changes.single, const SessionChoice(backend: 'gemini-cli'));
  });

  testWidgets('efforts of the chosen model are offered, with a default', (tester) async {
    final changes = await pump(tester, const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon'));
    expect(find.text(S.effortName('xhigh')), findsOneWidget);
    await tester.tap(find.byKey(const ValueKey('effort-low')));
    expect(changes.single, const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'low'));
  });

  testWidgets('picking a model brings its default effort', (tester) async {
    final changes = await pump(tester, const SessionChoice(backend: 'antigravity'));
    await tester.tap(find.byKey(const ValueKey('model-antigravity-null')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Gemini 3.8 Flash').last);
    await tester.pumpAndSettle();
    expect(changes.single, const SessionChoice(backend: 'antigravity', model: 'gemini-3.8-flash', effort: 'high'));
  });

  testWidgets('no efforts for a backend without them; no IDEs is explained', (tester) async {
    await pump(tester, const SessionChoice(backend: 'gemini-cli'));
    expect(find.text(S.effortLabel), findsNothing);
    expect(find.text(S.noIdesFound), findsOneWidget);
    expect(find.text(S.modelsFromKnownList), findsOneWidget);
  });

  testWidgets('the IDE to open at start can be chosen', (tester) async {
    final changes = await pump(tester, const SessionChoice(backend: 'antigravity'),
        ides: const [IdeInfo(id: 'vscode', title: 'VS Code')]);
    await tester.ensureVisible(find.byKey(const ValueKey('start-ide')));
    await tester.tap(find.byKey(const ValueKey('start-ide')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('VS Code').last);
    await tester.pumpAndSettle();
    expect(changes.single, 'ide:vscode');
  });

  test('summary line', () {
    expect(choiceSummary(gemini(), const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'high'),
        const IdeInfo(id: 'vscode', title: 'VS Code')), 'Antigravity (agy) · Gemini 4 Neon · Yüksek · VS Code');
    expect(choiceSummary(gemini(), const SessionChoice(backend: 'antigravity'), null), 'Antigravity (agy) · Varsayılan');
  });
}
