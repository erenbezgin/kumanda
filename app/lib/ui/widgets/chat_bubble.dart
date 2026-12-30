import 'package:flutter/material.dart';

import 'voice_button.dart';

/// One message of a chat; the agent's can be read aloud.
class ChatBubble extends StatelessWidget {
  const ChatBubble({super.key, required this.id, required this.text, required this.mine, this.voice = false});

  final Object id;
  final String text;
  final bool mine;
  final bool voice;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Align(
      alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * (mine ? 0.85 : 0.95)),
        child: Container(
          margin: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          padding: EdgeInsets.fromLTRB(12, 8, 12, mine ? 8 : 0),
          decoration: BoxDecoration(
            color: mine ? colors.primaryContainer : colors.surfaceContainerHigh,
            borderRadius: BorderRadius.circular(16),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (voice) Icon(Icons.mic, size: 14, color: mine ? colors.onPrimaryContainer : colors.outline),
              SelectableText(
                text,
                style: theme.textTheme.bodyMedium?.copyWith(color: mine ? colors.onPrimaryContainer : null),
              ),
              if (!mine) Align(alignment: Alignment.centerRight, heightFactor: 1, child: ReadAloudButton(id: id, text: text)),
            ],
          ),
        ),
      ),
    );
  }
}
