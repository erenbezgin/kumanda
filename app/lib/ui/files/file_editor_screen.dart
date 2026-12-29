/// Monospace text viewer and editor with conflict handling, encoding fallback,
/// mixed-EOL choice, unsaved-changes guard, download and delete.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';
import '../../protocol/jsonrpc.dart';
import '../../state/bridge_store.dart';
import '../../state/providers.dart';
import '../format.dart';
import '../widgets/connection_banner.dart';
import 'file_dialogs.dart';
import 'file_paths.dart';
import 'file_transfer.dart';
import 'file_write_banner.dart';

const _editorMono = TextStyle(fontFamily: 'monospace', fontSize: 13, height: 1.4);

/// Returns `true` when the file was deleted so the browser can refresh.
class FileEditorScreen extends ConsumerStatefulWidget {
  const FileEditorScreen({super.key, required this.path});

  final String path;

  @override
  ConsumerState<FileEditorScreen> createState() => _FileEditorScreenState();
}

class _FileEditorScreenState extends ConsumerState<FileEditorScreen> {
  final _controller = TextEditingController();
  FileReadResult? _file;
  String _savedText = '';
  String _version = '';
  String _encoding = 'utf-8';
  String _eol = 'lf';
  int _size = 0;
  String? _eolOverride;
  bool _loading = true;
  bool _saving = false;
  bool _dirty = false;
  bool _offerDownload = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  bool get _isMixedLocked => _file?.eol == 'mixed' && _eolOverride == null;
  bool get _effectiveEditable =>
      _file != null && ((_file!.editable && _file!.eol != 'mixed') || _eolOverride != null);

  Future<void> _load() async {
    if (!mounted) return;
    if (!ref.read(bridgeStatusProvider).isConnected) {
      setState(() {
        _loading = false;
        _error = S.errorNotConnected;
      });
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
      _offerDownload = false;
    });
    try {
      final file = await ref.read(bridgeStoreProvider.notifier).filesRead(widget.path);
      if (!mounted) return;
      _controller.text = file.text;
      setState(() {
        _file = file;
        _savedText = file.text;
        _version = file.version;
        _encoding = file.encoding;
        _eol = file.eol;
        _size = file.size;
        _eolOverride = null;
        _dirty = false;
      });
    } on RpcException catch (e) {
      if (!mounted) return;
      final offerDownload =
          e.code == RpcErrorCode.fileTooLarge || e.code == RpcErrorCode.notText;
      setState(() {
        _file = null;
        _offerDownload = offerDownload;
        _error = switch (e.code) {
          RpcErrorCode.fileTooLarge => S.fileTooLargeOfferDownload,
          RpcErrorCode.notText => S.fileNotTextOfferDownload,
          _ => errorText(e),
        };
      });
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _onTextChanged(String value) {
    final dirty = normalizeToLf(value) != _savedText;
    if (dirty != _dirty) setState(() => _dirty = dirty);
  }

  Future<bool> _save({String? overrideVersion, String? overrideEncoding}) async {
    final file = _file;
    if (file == null || _saving) return false;
    final normalized = normalizeToLf(_controller.text);
    final encoding = overrideEncoding ?? _encoding;
    final eol = _eolOverride ?? _eol;
    if (eol == 'mixed') {
      final chosen = await showEolChoiceDialog(context);
      if (chosen == null || !mounted) return false;
      setState(() => _eolOverride = chosen);
      return _save(overrideVersion: overrideVersion, overrideEncoding: overrideEncoding);
    }
    setState(() => _saving = true);
    try {
      final result = await ref
          .read(bridgeStoreProvider.notifier)
          .filesWrite(
            path: widget.path,
            text: normalized,
            encoding: encoding,
            eol: eol,
            baseVersion: overrideVersion ?? _version,
          );
      if (!mounted) return false;
      setState(() {
        _version = result.version;
        _size = result.size;
        _encoding = encoding;
        _eol = eol;
        _savedText = normalized;
        _dirty = normalizeToLf(_controller.text) != _savedText;
      });
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(const SnackBar(content: Text(S.saved)));
      return true;
    } on RpcException catch (e) {
      if (!mounted) return false;
      setState(() => _saving = false);
      if (e.code == RpcErrorCode.fileChanged) {
        final conflict = FileChangedError.tryParse(e);
        final choice = await showFileConflictDialog(context, error: conflict);
        if (!mounted) return false;
        switch (choice) {
          case FileConflictChoice.openRemote:
            await _load();
            return false;
          case FileConflictChoice.writeMine:
            final remoteVersion = conflict?.version;
            if (remoteVersion == null) return false;
            return _save(
              overrideVersion: remoteVersion,
              overrideEncoding: encoding,
            );
          case FileConflictChoice.cancel:
            return false;
        }
      }
      if (e.code == RpcErrorCode.fileOpFailed && rpcDataReason(e) == 'encoding') {
        if (!mounted) return false;
        final useUtf8 = await showEncodingFallbackDialog(context, encoding);
        if (!mounted) return false;
        if (useUtf8) {
          return _save(
            overrideVersion: overrideVersion,
            overrideEncoding: 'utf-8',
          );
        }
        return false;
      }
      if (mounted) showError(context, errorText(e));
      return false;
    } catch (e) {
      if (mounted) showError(context, errorText(e));
      return false;
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _chooseEol() async {
    final chosen = await showEolChoiceDialog(context);
    if (chosen != null && mounted) {
      setState(() => _eolOverride = chosen);
    }
  }

  Future<void> _download() async {
    final platform = ref.read(fileTransferPlatformProvider);
    final features = ref.read(bridgeStoreProvider).features.files;
    final store = ref.read(bridgeStoreProvider.notifier);
    final fileName = folderName(widget.path);
    final SaveTarget? picked;
    try {
      picked = await platform.pickSaveTarget(suggestedName: fileName);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
      return;
    }
    final target = picked;
    if (target == null || !mounted) return;

    final progress = ValueNotifier<TransferProgress>(const TransferProgress(done: 0, total: 0));
    final cancel = TransferCancelToken();
    final navigator = Navigator.of(context);
    var dialogOpen = true;
    unawaited(
      showDialog<void>(
        context: context,
        barrierDismissible: false,
        builder: (_) => TransferProgressDialog(
          title: S.downloadingTitle,
          fileName: target.name,
          progress: progress,
          cancelToken: cancel,
        ),
      ).whenComplete(() {
        dialogOpen = false;
        progress.dispose();
      }),
    );
    try {
      final saved = await downloadFile(
        store: store,
        platform: platform,
        path: widget.path,
        suggestedName: fileName,
        features: features,
        target: target,
        cancel: cancel,
        onProgress: (p) => progress.value = p,
      );
      if (dialogOpen && mounted) {
        navigator.pop();
        dialogOpen = false;
      }
      if (saved != null && mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(content: Text(S.downloadCompleted(saved.name))));
      }
    } catch (e) {
      if (dialogOpen && mounted) {
        navigator.pop();
        dialogOpen = false;
      }
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _delete() async {
    final confirmed = await showDeleteConfirmDialog(
      context,
      name: folderName(widget.path),
      isFolder: false,
    );
    if (!confirmed || !mounted) return;
    try {
      await ref
          .read(bridgeStoreProvider.notifier)
          .filesDelete(path: widget.path, version: _version);
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(const SnackBar(content: Text(S.deletedToRecycleBin)));
      setState(() => _dirty = false);
      Navigator.of(context).pop(true);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _confirmDiscardAndPop() async {
    final canSave = ref.read(bridgeStoreProvider).features.files.write && _effectiveEditable;
    final choice = await showUnsavedChangesDialog(context, canSave: canSave);
    if (!mounted) return;
    switch (choice) {
      case UnsavedChangesChoice.discard:
        setState(() => _dirty = false);
        Navigator.of(context).pop(false);
      case UnsavedChangesChoice.save:
        final saved = await _save();
        if (saved && mounted && !_dirty) {
          Navigator.of(context).pop(false);
        }
      case UnsavedChangesChoice.cancel:
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(bridgeStatusProvider, (previous, next) {
      if (next.isConnected && !(previous?.isConnected ?? false) && _file == null) {
        _load();
      }
    });
    final theme = Theme.of(context);
    final features = ref.watch(bridgeStoreProvider.select((s) => s.features));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final canWrite = features.files.write;
    final canEdit = canWrite && _file != null && _effectiveEditable;
    final eolLabel = (_eolOverride ?? _eol).toUpperCase();

    return PopScope(
      canPop: !_dirty,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) unawaited(_confirmDiscardAndPop());
      },
      child: Scaffold(
        appBar: AppBar(
          title: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(folderName(widget.path), overflow: TextOverflow.ellipsis),
              Text(
                widget.path,
                style: theme.textTheme.bodySmall,
                overflow: TextOverflow.ellipsis,
              ),
            ],
          ),
          actions: [
            IconButton(
              key: const ValueKey('file-download-button'),
              tooltip: S.download,
              icon: const Icon(Icons.download_outlined),
              onPressed: connected ? _download : null,
            ),
            if (canWrite && _file != null)
              IconButton(
                key: const ValueKey('file-delete-button'),
                tooltip: S.delete,
                icon: const Icon(Icons.delete_outline),
                onPressed: connected && !_saving ? _delete : null,
              ),
            if (canEdit)
              TextButton(
                key: const ValueKey('file-save-button'),
                onPressed: connected && _dirty && !_saving ? () => _save() : null,
                child: _saving
                    ? const SizedBox.square(
                        dimension: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Text(S.save),
              ),
          ],
        ),
        body: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const ConnectionBanner(),
            if (!canWrite) const FileWriteBanner(),
            if (_file != null) ...[
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
                color: theme.colorScheme.surfaceContainerLow,
                child: Text(
                  [_encoding, eolLabel, formatBytes(_size)].join(' · '),
                  style: theme.textTheme.bodySmall,
                ),
              ),
              if (canWrite && _isMixedLocked)
                Material(
                  color: theme.colorScheme.tertiaryContainer,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
                    child: Row(
                      children: [
                        const Expanded(child: Text(S.fileMixedEolNote)),
                        TextButton(
                          onPressed: _chooseEol,
                          child: const Text(S.chooseEol),
                        ),
                      ],
                    ),
                  ),
                )
              else if (canWrite && !_effectiveEditable)
                Material(
                  color: theme.colorScheme.surfaceContainerHighest,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
                    child: Text(S.fileReadOnlyNote, style: theme.textTheme.bodySmall),
                  ),
                ),
              const Divider(height: 1),
            ],
            Expanded(child: _buildBody(theme, canEdit: canEdit, connected: connected)),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(ThemeData theme, {required bool canEdit, required bool connected}) {
    if (_loading) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                _offerDownload ? Icons.insert_drive_file_outlined : Icons.error_outline,
                size: 40,
                color: theme.colorScheme.onSurfaceVariant,
              ),
              const SizedBox(height: 12),
              Text(_error!, textAlign: TextAlign.center),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                children: [
                  if (_offerDownload)
                    FilledButton.icon(
                      onPressed: connected ? _download : null,
                      icon: const Icon(Icons.download_outlined),
                      label: const Text(S.download),
                    ),
                  TextButton(onPressed: _load, child: const Text(S.retry)),
                ],
              ),
            ],
          ),
        ),
      );
    }
    if (canEdit) {
      return TextField(
        key: const ValueKey('file-editor-field'),
        controller: _controller,
        expands: true,
        maxLines: null,
        minLines: null,
        keyboardType: TextInputType.multiline,
        textAlignVertical: TextAlignVertical.top,
        style: _editorMono,
        decoration: const InputDecoration(
          border: InputBorder.none,
          contentPadding: EdgeInsets.all(12),
        ),
        onChanged: _onTextChanged,
      );
    }
    return SingleChildScrollView(
      padding: const EdgeInsets.all(12),
      child: SelectableText(
        _controller.text,
        key: const ValueKey('file-viewer-text'),
        style: _editorMono,
      ),
    );
  }
}
