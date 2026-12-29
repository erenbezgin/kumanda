/// Dialogs used across the file screens: conflict resolution, delete
/// confirmation, new file/folder name, unsaved changes, encoding/EOL, and
/// transfer progress.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';
import '../format.dart';
import 'file_paths.dart';
import 'file_transfer.dart';

enum FileConflictChoice { openRemote, writeMine, cancel }

enum UnsavedChangesChoice { cancel, discard, save }

/// Shows the three-button conflict dialog from TASARIM.md §4.2.
Future<FileConflictChoice> showFileConflictDialog(
  BuildContext context, {
  FileChangedError? error,
  bool isUpload = false,
}) async {
  final size = error?.size == null ? null : formatBytes(error!.size);
  final modifiedAt = error?.modifiedAt == null ? null : formatTimestamp(error!.modifiedAt!);
  final canOverwrite = error?.version != null;
  final choice = await showDialog<FileConflictChoice>(
    context: context,
    barrierDismissible: false,
    builder: (context) => AlertDialog(
      title: Text(isUpload ? S.fileUploadExistsTitle : S.fileConflictTitle),
      content: Text(
        isUpload
            ? S.fileUploadExistsBody(size: size, modifiedAt: modifiedAt)
            : S.fileConflictBody(size: size, modifiedAt: modifiedAt),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context, FileConflictChoice.cancel),
          child: const Text(S.cancel),
        ),
        OutlinedButton(
          onPressed: () => Navigator.pop(context, FileConflictChoice.openRemote),
          child: const Text(S.conflictOpenRemote),
        ),
        FilledButton(
          onPressed: canOverwrite
              ? () => Navigator.pop(context, FileConflictChoice.writeMine)
              : null,
          child: const Text(S.conflictWriteMine),
        ),
      ],
    ),
  );
  return choice ?? FileConflictChoice.cancel;
}

Future<bool> showDeleteConfirmDialog(
  BuildContext context, {
  required String name,
  required bool isFolder,
  int? items,
}) async {
  final confirmed = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: Text(isFolder ? S.deleteFolderTitle : S.deleteFileTitle),
      content: Text(
        isFolder ? S.deleteFolderQuestion(name, items) : S.deleteFileQuestion(name),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context, false),
          child: const Text(S.cancel),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, true),
          child: const Text(S.delete),
        ),
      ],
    ),
  );
  return confirmed ?? false;
}

Future<String?> showNamePromptDialog(
  BuildContext context, {
  required String title,
  required String label,
  String confirmLabel = S.create,
}) => showDialog<String>(
  context: context,
  builder: (_) => _NamePromptDialog(
    title: title,
    label: label,
    confirmLabel: confirmLabel,
  ),
);

class _NamePromptDialog extends StatefulWidget {
  const _NamePromptDialog({
    required this.title,
    required this.label,
    required this.confirmLabel,
  });

  final String title;
  final String label;
  final String confirmLabel;

  @override
  State<_NamePromptDialog> createState() => _NamePromptDialogState();
}

class _NamePromptDialogState extends State<_NamePromptDialog> {
  final _controller = TextEditingController();
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _submit() {
    final name = _controller.text;
    final error = validateNewEntryName(name);
    if (error != null) {
      setState(() => _error = error);
      return;
    }
    Navigator.pop(context, name);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(widget.title),
    content: TextField(
      controller: _controller,
      autofocus: true,
      decoration: InputDecoration(labelText: widget.label, errorText: _error),
      onChanged: (_) {
        if (_error != null) setState(() => _error = null);
      },
      onSubmitted: (_) => _submit(),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text(S.cancel),
      ),
      FilledButton(onPressed: _submit, child: Text(widget.confirmLabel)),
    ],
  );
}

Future<UnsavedChangesChoice> showUnsavedChangesDialog(
  BuildContext context, {
  required bool canSave,
}) async {
  final choice = await showDialog<UnsavedChangesChoice>(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text(S.unsavedChangesTitle),
      content: const Text(S.unsavedChangesBody),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context, UnsavedChangesChoice.cancel),
          child: const Text(S.cancel),
        ),
        TextButton(
          onPressed: () => Navigator.pop(context, UnsavedChangesChoice.discard),
          child: const Text(S.discardChanges),
        ),
        if (canSave)
          FilledButton(
            onPressed: () => Navigator.pop(context, UnsavedChangesChoice.save),
            child: const Text(S.save),
          ),
      ],
    ),
  );
  return choice ?? UnsavedChangesChoice.cancel;
}

Future<bool> showEncodingFallbackDialog(BuildContext context, String encoding) async {
  final saveUtf8 = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      title: const Text(S.encodingErrorTitle),
      content: Text(S.encodingErrorBody(encoding)),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context, false),
          child: const Text(S.cancel),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, true),
          child: const Text(S.saveAsUtf8),
        ),
      ],
    ),
  );
  return saveUtf8 ?? false;
}

Future<String?> showEolChoiceDialog(BuildContext context) => showDialog<String>(
  context: context,
  builder: (context) => AlertDialog(
    title: const Text(S.chooseEolTitle),
    content: const Text(S.chooseEolBody),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text(S.cancel),
      ),
      OutlinedButton(
        onPressed: () => Navigator.pop(context, 'lf'),
        child: const Text(S.eolLf),
      ),
      FilledButton(
        onPressed: () => Navigator.pop(context, 'crlf'),
        child: const Text(S.eolCrlf),
      ),
    ],
  ),
);

/// Non-dismissible progress dialog driven by [progress].
class TransferProgressDialog extends StatelessWidget {
  const TransferProgressDialog({
    super.key,
    required this.title,
    required this.fileName,
    required this.progress,
    required this.cancelToken,
  });

  final String title;
  final String fileName;
  final ValueNotifier<TransferProgress> progress;
  final TransferCancelToken cancelToken;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder<TransferProgress>(
    valueListenable: progress,
    builder: (context, value, _) {
      final status = value.restarting
          ? S.downloadRestarting
          : value.total > 0
          ? '${formatBytes(value.done)} / ${formatBytes(value.total)}'
          : formatBytes(value.done);
      return AlertDialog(
        title: Text(title),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(fileName, maxLines: 2, overflow: TextOverflow.ellipsis),
            const SizedBox(height: 12),
            LinearProgressIndicator(value: value.restarting ? null : value.fraction),
            if (status.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(status, style: Theme.of(context).textTheme.bodySmall),
            ],
          ],
        ),
        actions: [
          TextButton(
            onPressed: cancelToken.cancel,
            child: const Text(S.cancel),
          ),
        ],
      );
    },
  );
}
