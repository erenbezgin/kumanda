/// Bottom sheet for running, adding, editing, and deleting saved quick
/// commands (label, text, "Enter'a da bas").
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/terminal_models.dart';
import '../../state/terminal_settings.dart';

Future<TerminalQuickCommand?> showQuickCommandsSheet(BuildContext context) =>
    showModalBottomSheet<TerminalQuickCommand>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => const _QuickCommandsSheet(),
    );

class _QuickCommandsSheet extends ConsumerWidget {
  const _QuickCommandsSheet();

  Future<void> _editCommand(
    BuildContext context,
    WidgetRef ref, {
    TerminalQuickCommand? existing,
  }) async {
    final result = await showDialog<({String label, String command, bool sendEnter})>(
      context: context,
      builder: (_) => _QuickCommandDialog(existing: existing),
    );
    if (result == null || !context.mounted) return;
    final notifier = ref.read(terminalSettingsProvider.notifier);
    if (existing == null) {
      await notifier.addQuickCommand(
        label: result.label,
        command: result.command,
        sendEnter: result.sendEnter,
      );
    } else {
      await notifier.updateQuickCommand(
        existing.copyWith(
          label: result.label,
          command: result.command,
          sendEnter: result.sendEnter,
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final commands = ref.watch(terminalSettingsProvider).value?.quickCommands ?? const [];
    return SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(context).height * 0.7),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(S.terminalQuickCommands, style: theme.textTheme.titleLarge),
                  ),
                  FilledButton.tonalIcon(
                    onPressed: () => _editCommand(context, ref),
                    icon: const Icon(Icons.add),
                    label: const Text(S.terminalAddQuickCommand),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              const Divider(height: 1),
              if (commands.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 32),
                  child: Text(
                    S.terminalNoQuickCommands,
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodyMedium?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                )
              else
                Flexible(
                  child: ListView.builder(
                    shrinkWrap: true,
                    itemCount: commands.length,
                    itemBuilder: (context, index) {
                      final cmd = commands[index];
                      return ListTile(
                        title: Text(cmd.label, maxLines: 1, overflow: TextOverflow.ellipsis),
                        subtitle: Text(
                          cmd.sendEnter
                              ? '${cmd.command} · ${S.terminalQuickCommandEnter}'
                              : cmd.command,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
                        ),
                        onTap: () => Navigator.of(context).pop(cmd),
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            IconButton(
                              tooltip: S.terminalEditQuickCommand,
                              icon: const Icon(Icons.edit_outlined),
                              onPressed: () => _editCommand(context, ref, existing: cmd),
                            ),
                            IconButton(
                              tooltip: S.delete,
                              icon: const Icon(Icons.delete_outline),
                              onPressed: () => ref
                                  .read(terminalSettingsProvider.notifier)
                                  .removeQuickCommand(cmd.id),
                            ),
                          ],
                        ),
                      );
                    },
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _QuickCommandDialog extends StatefulWidget {
  const _QuickCommandDialog({this.existing});

  final TerminalQuickCommand? existing;

  @override
  State<_QuickCommandDialog> createState() => _QuickCommandDialogState();
}

class _QuickCommandDialogState extends State<_QuickCommandDialog> {
  late final _label = TextEditingController(text: widget.existing?.label ?? '');
  late final _command = TextEditingController(text: widget.existing?.command ?? '');
  late bool _sendEnter = widget.existing?.sendEnter ?? true;
  String? _error;

  @override
  void dispose() {
    _label.dispose();
    _command.dispose();
    super.dispose();
  }

  void _save() {
    final label = _label.text.trim();
    final command = _command.text;
    if (label.isEmpty || command.isEmpty) {
      setState(() => _error = S.terminalQuickCommandValidation);
      return;
    }
    Navigator.of(context).pop((label: label, command: command, sendEnter: _sendEnter));
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(
      widget.existing == null ? S.terminalAddQuickCommand : S.terminalEditQuickCommand,
    ),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _label,
            autofocus: true,
            decoration: const InputDecoration(labelText: S.terminalQuickCommandLabel),
            onChanged: (_) {
              if (_error != null) setState(() => _error = null);
            },
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _command,
            minLines: 1,
            maxLines: 4,
            autocorrect: false,
            enableSuggestions: false,
            style: const TextStyle(fontFamily: 'monospace'),
            decoration: const InputDecoration(labelText: S.terminalQuickCommandText),
            onChanged: (_) {
              if (_error != null) setState(() => _error = null);
            },
          ),
          const SizedBox(height: 8),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text(S.terminalQuickCommandEnter),
            value: _sendEnter,
            onChanged: (value) => setState(() => _sendEnter = value),
          ),
          if (_error != null)
            Text(
              _error!,
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.error,
              ),
            ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const Text(S.cancel),
      ),
      FilledButton(onPressed: _save, child: const Text(S.save)),
    ],
  );
}
