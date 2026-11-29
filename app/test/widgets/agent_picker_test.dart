import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/ui/widgets/agent_picker.dart';
import 'package:kumanda/ui/widgets/shared_folder_warning.dart';

const agents = [
  AgentInfo(id: 'claude', title: 'Claude Code', availability: AgentAvailability.available, message: 'Hazır'),
  AgentInfo(id: 'codex', title: 'Codex', availability: AgentAvailability.available, message: 'Hazır'),
  AgentInfo(
    id: 'gemini',
    title: 'Gemini CLI',
    availability: AgentAvailability.notLoggedIn,
    message: 'GEMINI_API_KEY ayarlanmamış.',
  ),
];

void main() {
  testWidgets('available agents can be picked; others are greyed with the reason', (tester) async {
    final picked = <String>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: AgentPicker(agents: agents, selected: 'claude', onSelected: picked.add),
        ),
      ),
    );
    expect(find.text('Claude Code'), findsOneWidget);
    expect(find.text('Codex'), findsOneWidget);
    expect(find.text('Gemini CLI'), findsOneWidget);
    expect(find.text('Giriş yapılmamış · GEMINI_API_KEY ayarlanmamış.'), findsOneWidget);
    expect(find.byIcon(Icons.check_circle), findsOneWidget); // the selected one

    await tester.tap(find.text('Codex'));
    await tester.tap(find.text('Gemini CLI'));
    expect(picked, ['codex']);
    final gemini = tester.widget<ListTile>(
      find.descendant(of: find.byKey(const ValueKey('agent-gemini')), matching: find.byType(ListTile)),
    );
    expect(gemini.enabled, isFalse);
  });

  testWidgets('the shared folder warning names the other agents', (tester) async {
    await tester.pumpWidget(
      const MaterialApp(home: Scaffold(body: SharedFolderWarning(agents: ['Codex']))),
    );
    expect(
      find.text("Bu klasörde Codex agent'ı da çalışıyor, aynı dosyaları değiştirebilirler."),
      findsOneWidget,
    );
  });

  test('warning text for several agents, each named once', () {
    expect(
      S.sharedFolderWarning(['Codex', 'Claude Code', 'Codex', 'Gemini CLI']),
      "Bu klasörde Codex, Claude Code ve Gemini CLI agent'ları da çalışıyor, aynı dosyaları değiştirebilirler.",
    );
  });
}
