/// The microphone next to a text field: tap, speak, and the words land in the field.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../state/voice.dart';
import '../format.dart';
import '../theme.dart';

String voiceProblemText(VoiceProblem problem) => switch (problem) {
  VoiceProblem.unavailable => S.voiceUnavailable,
  VoiceProblem.denied => S.voiceDenied,
  VoiceProblem.network => S.voiceNetwork,
  VoiceProblem.nothing => S.voiceNothingHeard,
  VoiceProblem.failed || VoiceProblem.hidden => S.voiceFailed,
};

class DictateButton extends ConsumerStatefulWidget {
  const DictateButton({super.key, required this.controller, this.enabled = true});

  final TextEditingController controller;
  final bool enabled;

  @override
  ConsumerState<DictateButton> createState() => _DictateButtonState();
}

class _DictateButtonState extends ConsumerState<DictateButton> {
  /// The text before this dictation; null while this button is not listening.
  String? _before;
  late final VoiceController _voice = ref.read(voiceProvider.notifier);

  @override
  void dispose() {
    if (_before != null) Future.microtask(_voice.cancel);
    super.dispose();
  }

  void _show(String words) {
    final before = _before ?? widget.controller.text;
    final text = before.isEmpty || words.isEmpty ? '$before$words' : '${before.trimRight()} $words';
    widget.controller.value = TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: text.length),
    );
  }

  Future<void> _toggle() async {
    if (_before != null) return _voice.stopListening();
    setState(() => _before = widget.controller.text);
    await _voice.listen(
      onHeard: (text) {
        if (!mounted) return;
        _show(text);
        setState(() => _before = null);
      },
      onProblem: (problem) {
        if (!mounted) return;
        setState(() => _before = null);
        if (problem != VoiceProblem.hidden) showError(context, voiceProblemText(problem));
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(voiceProvider, (_, next) {
      if (_before == null) return;
      if (next.listening) {
        if (next.partial.isNotEmpty) _show(next.partial);
      } else {
        // Something else took the microphone; results were handled before this runs.
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && !ref.read(voiceProvider).listening) setState(() => _before = null);
        });
      }
    });
    final listening = _before != null;
    final colors = StatusColors.of(context).working;
    return IconButton(
      tooltip: listening ? S.stopListening : S.speak,
      onPressed: widget.enabled || listening ? _toggle : null,
      style: listening ? IconButton.styleFrom(backgroundColor: colors.surface, foregroundColor: colors.text) : null,
      icon: Icon(listening ? Icons.graphic_eq : Icons.mic_none),
    );
  }
}

/// Reads one text aloud, or stops.
class ReadAloudButton extends ConsumerWidget {
  const ReadAloudButton({super.key, required this.text, required this.id});

  final String text;
  final Object id;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final reading = ref.watch(voiceProvider.select((v) => v.speaking == id));
    final voice = ref.read(voiceProvider.notifier);
    return IconButton(
      tooltip: reading ? S.stopReading : S.readAloud,
      visualDensity: VisualDensity.compact,
      iconSize: 18,
      onPressed: () => reading ? voice.cancel() : voice.speak(text, key: id),
      icon: Icon(reading ? Icons.stop_circle_outlined : Icons.volume_up_outlined),
    );
  }
}
