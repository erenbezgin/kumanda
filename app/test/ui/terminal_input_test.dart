import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/ui/terminal/terminal_input.dart';

void main() {
  late String sent;

  Future<TerminalInputState> pump(WidgetTester tester) async {
    sent = '';
    final focus = FocusNode();
    addTearDown(focus.dispose);
    await tester.pumpWidget(
      MaterialApp(
        home: TerminalInput(
          focusNode: focus,
          onText: (text) => sent += text,
          onBackspace: () => sent += '<',
          onEnter: () => sent += '\r',
          child: Focus(focusNode: focus, child: const SizedBox()),
        ),
      ),
    );
    focus.requestFocus();
    await tester.pump();
    return tester.state<TerminalInputState>(find.byType(TerminalInput));
  }

  TextEditingDelta insert(String old, String text) => TextEditingDeltaInsertion(
    oldText: old,
    textInserted: text,
    insertionOffset: old.length,
    selection: TextSelection.collapsed(offset: old.length + text.length),
    composing: TextRange.empty,
  );

  TextEditingDelta replace(String old, int start, String text) => TextEditingDeltaReplacement(
    oldText: old,
    replacedRange: TextRange(start: start, end: old.length),
    replacementText: text,
    selection: TextSelection.collapsed(offset: start + text.length),
    composing: TextRange(start: start, end: start + text.length),
  );

  testWidgets('fast letters are sent once', (tester) async {
    final input = await pump(tester);
    for (final (old, letter) in [('  ', 'k'), ('  k', 'a'), ('  ka', 'n'), ('  kan', 'i')]) {
      input.updateEditingValueWithDeltas([insert(old, letter)]);
    }
    expect(sent, 'kani');
  });

  testWidgets('letters typed before a reset arrives are sent once', (tester) async {
    final input = await pump(tester);
    input.updateEditingValueWithDeltas([insert('  ls', '\n')]);
    // Still based on the text from before the reset.
    input.updateEditingValueWithDeltas([insert('  ls\n', 'c')]);
    input.updateEditingValueWithDeltas([insert('  ', 'd')]);
    expect(sent, '\rcd');
  });

  testWidgets('a word the keyboard rewrites is corrected, not repeated', (tester) async {
    final input = await pump(tester);
    input.updateEditingValueWithDeltas([replace('  ', 2, 'gi')]);
    input.updateEditingValueWithDeltas([replace('  gi', 2, 'git')]);
    input.updateEditingValueWithDeltas([replace('  git', 2, 'gin')]);
    expect(sent, 'git<n');
  });

  testWidgets('backspace works on an empty field, again and again', (tester) async {
    final input = await pump(tester);
    for (var i = 0; i < 3; i++) {
      input.updateEditingValueWithDeltas([
        const TextEditingDeltaDeletion(
          oldText: '  ',
          deletedRange: TextRange(start: 1, end: 2),
          selection: TextSelection.collapsed(offset: 1),
          composing: TextRange.empty,
        ),
      ]);
      expect(input.currentTextEditingValue.text, '  ');
    }
    expect(sent, '<<<');
  });

  testWidgets('enter key of the keyboard is sent and the field learns nothing', (tester) async {
    final input = await pump(tester);
    input.performAction(TextInputAction.newline);
    expect(sent, '\r');
    final config = tester.testTextInput.setClientArgs!;
    expect(config['enableSuggestions'], isFalse);
    expect(config['autocorrect'], isFalse);
    expect(config['enableIMEPersonalizedLearning'], isFalse);
  });
}
