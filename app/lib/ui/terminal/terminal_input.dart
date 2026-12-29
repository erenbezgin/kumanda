import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Soft keyboard input for the terminal.
///
/// xterm's own field empties itself after every letter, so a second letter that
/// arrives before that reset sends the first one again ("kanit" became "kaanit").
/// Each delta here says which text it was typed into, so only what really
/// changed is sent.
class TerminalInput extends StatefulWidget {
  const TerminalInput({
    super.key,
    required this.focusNode,
    required this.onText,
    required this.onBackspace,
    required this.onEnter,
    required this.child,
  });

  final FocusNode focusNode;
  final ValueChanged<String> onText;
  final VoidCallback onBackspace;
  final VoidCallback onEnter;
  final Widget child;

  @override
  State<TerminalInput> createState() => TerminalInputState();
}

class TerminalInputState extends State<TerminalInput> with TextInputClient, DeltaTextInputClient {
  /// Something for the keyboard to delete, so backspace works on an empty field.
  static const _padding = TextEditingValue(
    text: '  ',
    selection: TextSelection.collapsed(offset: 2),
  );

  TextInputConnection? _connection;
  TextEditingValue _value = _padding;

  @override
  void initState() {
    super.initState();
    widget.focusNode.addListener(_onFocusChanged);
  }

  @override
  void didUpdateWidget(TerminalInput oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.focusNode != widget.focusNode) {
      oldWidget.focusNode.removeListener(_onFocusChanged);
      widget.focusNode.addListener(_onFocusChanged);
    }
  }

  @override
  void dispose() {
    widget.focusNode.removeListener(_onFocusChanged);
    _connection?.close();
    super.dispose();
  }

  void _onFocusChanged() {
    if (widget.focusNode.hasFocus) {
      showKeyboard();
    } else {
      _connection?.close();
      _connection = null;
    }
  }

  void showKeyboard() {
    if (!widget.focusNode.hasFocus) {
      widget.focusNode.requestFocus();
      return;
    }
    if (_connection?.attached != true) {
      _value = _padding;
      _connection = TextInput.attach(
        this,
        TextInputConfiguration(
          viewId: View.of(context).viewId,
          // No suggestions or learning: commands and passwords are typed here.
          inputType: TextInputType.visiblePassword,
          inputAction: TextInputAction.newline,
          autocorrect: false,
          enableSuggestions: false,
          enableIMEPersonalizedLearning: false,
          enableDeltaModel: true,
        ),
      )..setEditingState(_padding);
    }
    _connection!.show();
  }

  /// Forgets the typed line: call after a key that moves the terminal's cursor.
  void reset() {
    _value = _padding;
    if (_connection?.attached == true) _connection!.setEditingState(_padding);
  }

  @override
  void updateEditingValueWithDeltas(List<TextEditingDelta> deltas) {
    for (final delta in deltas) {
      _value = delta.apply(_value);
      _send(delta.oldText, _value.text);
    }
    if (_value.text.length < _padding.text.length) reset();
  }

  @override
  void updateEditingValue(TextEditingValue value) {
    final old = _value.text;
    _value = value;
    _send(old, value.text);
    if (value.text.length < _padding.text.length) reset();
  }

  void _send(String old, String now) {
    final before = old.runes.toList();
    final after = now.runes.toList();
    var same = 0;
    while (same < before.length && same < after.length && before[same] == after[same]) {
      same++;
    }
    for (var i = same; i < before.length; i++) {
      widget.onBackspace();
    }
    final parts = String.fromCharCodes(after.skip(same)).split('\n');
    for (final (i, part) in parts.indexed) {
      if (i > 0) _enter();
      if (part.isNotEmpty) widget.onText(part);
    }
  }

  void _enter() {
    widget.onEnter();
    reset();
  }

  @override
  void performAction(TextInputAction action) => _enter();

  @override
  void connectionClosed() => _connection = null;

  @override
  TextEditingValue get currentTextEditingValue => _value;

  @override
  AutofillScope? get currentAutofillScope => null;

  @override
  void updateFloatingCursor(RawFloatingCursorPoint point) {}

  @override
  void showAutocorrectionPromptRect(int start, int end) {}

  @override
  void performPrivateCommand(String action, Map<String, dynamic> data) {}

  @override
  Widget build(BuildContext context) => widget.child;
}
