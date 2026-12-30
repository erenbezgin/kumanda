/// Folder browser starting at allowed roots, with search, download, and
/// write actions (new file, new folder, upload, delete) gated by
/// `features.files.write`.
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
import 'file_editor_screen.dart';
import 'file_paths.dart';
import 'file_search_screen.dart';
import 'file_transfer.dart';
import 'file_write_banner.dart';

class FilesScreen extends ConsumerStatefulWidget {
  const FilesScreen({super.key, this.initialPath, this.embedded = false});

  final String? initialPath;

  /// Inside a project's tab: no title and back arrow of its own.
  final bool embedded;

  @override
  ConsumerState<FilesScreen> createState() => _FilesScreenState();
}

class _FilesScreenState extends ConsumerState<FilesScreen> {
  FileListing? _listing;
  String? _currentPath;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _currentPath = widget.initialPath;
    WidgetsBinding.instance.addPostFrameCallback((_) => _load(_currentPath));
  }

  Future<void> _load(String? path) async {
    if (!mounted) return;
    if (!ref.read(bridgeStatusProvider).isConnected) {
      setState(() {
        _currentPath = path;
        _loading = false;
        _error = S.errorNotConnected;
      });
      return;
    }
    setState(() {
      _currentPath = path;
      _loading = true;
      _error = null;
    });
    try {
      final listing = await ref.read(bridgeStoreProvider.notifier).filesList(path);
      if (!mounted) return;
      setState(() => _listing = listing);
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _openSearch() async {
    final path = _listing?.path;
    if (path == null) {
      showError(context, S.searchOpenFolderFirst);
      return;
    }
    final folder = await Navigator.of(context).push<String>(
      MaterialPageRoute<String>(builder: (_) => FileSearchScreen(rootPath: path)),
    );
    if (folder != null && mounted) await _load(folder);
  }

  Future<void> _openFile(FileEntry entry) async {
    final deleted = await Navigator.of(context).push<bool>(
      MaterialPageRoute<bool>(builder: (_) => FileEditorScreen(path: entry.path)),
    );
    if ((deleted ?? false) && mounted) await _load(_currentPath);
  }

  Future<void> _newFile() async {
    final dir = _listing?.path;
    if (dir == null) return;
    final name = await showNamePromptDialog(
      context,
      title: S.newFile,
      label: S.fileNameLabel,
    );
    if (name == null || !mounted) return;
    final path = joinChildPath(dir, name);
    try {
      await ref
          .read(bridgeStoreProvider.notifier)
          .filesWrite(
            path: path,
            text: '',
            encoding: 'utf-8',
            eol: 'lf',
            baseVersion: null,
          );
      if (!mounted) return;
      await _load(dir);
      if (!mounted) return;
      final deleted = await Navigator.of(context).push<bool>(
        MaterialPageRoute<bool>(builder: (_) => FileEditorScreen(path: path)),
      );
      if ((deleted ?? false) && mounted) await _load(dir);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _newFolder() async {
    final dir = _listing?.path;
    if (dir == null) return;
    final name = await showNamePromptDialog(
      context,
      title: S.newFolder,
      label: S.folderNameLabel,
    );
    if (name == null || !mounted) return;
    final path = joinChildPath(dir, name);
    try {
      await ref.read(bridgeStoreProvider.notifier).filesCreateFolder(path);
      if (mounted) await _load(dir);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _download(FileEntry entry) async {
    final platform = ref.read(fileTransferPlatformProvider);
    final features = ref.read(bridgeStoreProvider).features.files;
    final store = ref.read(bridgeStoreProvider.notifier);
    final SaveTarget? picked;
    try {
      picked = await platform.pickSaveTarget(suggestedName: entry.name);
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
        path: entry.path,
        suggestedName: entry.name,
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

  Future<void> _upload() async {
    final dir = _listing?.path;
    if (dir == null) return;
    final platform = ref.read(fileTransferPlatformProvider);
    final UploadSource? source;
    try {
      source = await platform.pickUploadSource();
    } catch (e) {
      if (mounted) showError(context, errorText(e));
      return;
    }
    if (source == null || !mounted) return;
    final nameError = validateNewEntryName(source.name);
    if (nameError != null) {
      await _safeCloseUpload(platform, source.id);
      if (mounted) showError(context, nameError);
      return;
    }
    final targetPath = joinChildPath(dir, source.name);
    try {
      await _runUploadAttempt(platform, source, targetPath, dir, baseVersion: null);
    } finally {
      await _safeCloseUpload(platform, source.id);
    }
  }

  Future<void> _runUploadAttempt(
    FileTransferPlatform platform,
    UploadSource source,
    String targetPath,
    String dir, {
    required String? baseVersion,
  }) async {
    final features = ref.read(bridgeStoreProvider).features.files;
    final store = ref.read(bridgeStoreProvider.notifier);
    final progress = ValueNotifier<TransferProgress>(
      TransferProgress(done: 0, total: source.size),
    );
    final cancel = TransferCancelToken();
    final navigator = Navigator.of(context);
    var dialogOpen = true;
    unawaited(
      showDialog<void>(
        context: context,
        barrierDismissible: false,
        builder: (_) => TransferProgressDialog(
          title: S.uploadingTitle,
          fileName: source.name,
          progress: progress,
          cancelToken: cancel,
        ),
      ).whenComplete(() {
        dialogOpen = false;
        progress.dispose();
      }),
    );
    try {
      await uploadFile(
        store: store,
        platform: platform,
        source: source,
        targetPath: targetPath,
        features: features,
        baseVersion: baseVersion,
        cancel: cancel,
        onProgress: (p) => progress.value = p,
      );
      if (dialogOpen && mounted) {
        navigator.pop();
        dialogOpen = false;
      }
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(S.uploadCompleted(source.name))));
      await _load(dir);
    } on RpcException catch (e) {
      if (dialogOpen && mounted) {
        navigator.pop();
        dialogOpen = false;
      }
      if (!mounted) return;
      if (e.code == RpcErrorCode.fileChanged) {
        final conflict = FileChangedError.tryParse(e);
        final choice = await showFileConflictDialog(
          context,
          error: conflict,
          isUpload: true,
        );
        if (!mounted) return;
        switch (choice) {
          case FileConflictChoice.openRemote:
            await Navigator.of(context).push(
              MaterialPageRoute<bool>(builder: (_) => FileEditorScreen(path: targetPath)),
            );
          case FileConflictChoice.writeMine:
            final remoteVersion = conflict?.version;
            if (remoteVersion != null && baseVersion != remoteVersion) {
              await _runUploadAttempt(
                platform,
                source,
                targetPath,
                dir,
                baseVersion: remoteVersion,
              );
            }
          case FileConflictChoice.cancel:
            break;
        }
        return;
      }
      showError(context, errorText(e));
    } catch (e) {
      if (dialogOpen && mounted) {
        navigator.pop();
        dialogOpen = false;
      }
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _deleteEntry(FileEntry entry) async {
    final store = ref.read(bridgeStoreProvider.notifier);
    final FileStat stat;
    try {
      stat = await store.filesStat(entry.path);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
      return;
    }
    if (!mounted) return;
    if (entry.isFolder && stat.items != null && stat.items! > 2000) {
      showError(context, S.deleteFolderTooManyItems);
      return;
    }
    final confirmed = await showDeleteConfirmDialog(
      context,
      name: entry.name,
      isFolder: entry.isFolder,
      items: entry.isFolder ? stat.items : null,
    );
    if (!confirmed || !mounted) return;
    try {
      await store.filesDelete(
        path: entry.path,
        version: entry.isFolder ? null : stat.version,
        items: entry.isFolder ? stat.items : null,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(const SnackBar(content: Text(S.deletedToRecycleBin)));
      await _load(_currentPath);
    } catch (e) {
      if (mounted) {
        showError(context, errorText(e));
        await _load(_currentPath);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(bridgeStatusProvider, (previous, next) {
      if (next.isConnected && !(previous?.isConnected ?? false) && _listing == null) {
        _load(_currentPath);
      }
    });
    final theme = Theme.of(context);
    final features = ref.watch(bridgeStoreProvider.select((s) => s.features));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final canWrite = features.files.write;
    final listing = _listing;
    final path = listing?.path;
    final isRootList = listing == null || listing.isRootList;

    return Scaffold(
      appBar: AppBar(
        automaticallyImplyLeading: !widget.embedded,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(path == null ? S.filesTitle : folderName(path), overflow: TextOverflow.ellipsis),
            if (path != null)
              Text(path, style: theme.textTheme.bodySmall, overflow: TextOverflow.ellipsis),
          ],
        ),
        actions: [
          IconButton(
            key: const ValueKey('files-search-button'),
            tooltip: S.fileSearchTitle,
            icon: const Icon(Icons.search),
            onPressed: connected && path != null ? _openSearch : null,
          ),
          IconButton(
            tooltip: S.refresh,
            icon: const Icon(Icons.refresh),
            onPressed: connected ? () => _load(_currentPath) : null,
          ),
        ],
      ),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const ConnectionBanner(),
          if (!canWrite) const FileWriteBanner(),
          if (listing != null && !listing.isRootList)
            Material(
              color: theme.colorScheme.surfaceContainerLow,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton.icon(
                    key: const ValueKey('files-up-button'),
                    onPressed: _loading ? null : () => _load(listing.parent),
                    icon: const Icon(Icons.arrow_upward),
                    label: Text(listing.parent != null ? S.upOneFolder : S.backToRoots),
                  ),
                ),
              ),
            ),
          if (canWrite && connected && !isRootList)
            Material(
              color: theme.colorScheme.surfaceContainerLow,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                child: Wrap(
                  spacing: 8,
                  runSpacing: 4,
                  children: [
                    ActionChip(
                      key: const ValueKey('files-new-file-button'),
                      avatar: const Icon(Icons.note_add_outlined, size: 18),
                      label: const Text(S.newFile),
                      onPressed: _loading ? null : _newFile,
                    ),
                    ActionChip(
                      key: const ValueKey('files-new-folder-button'),
                      avatar: const Icon(Icons.create_new_folder_outlined, size: 18),
                      label: const Text(S.newFolder),
                      onPressed: _loading ? null : _newFolder,
                    ),
                    ActionChip(
                      key: const ValueKey('files-upload-button'),
                      avatar: const Icon(Icons.upload_file_outlined, size: 18),
                      label: const Text(S.upload),
                      onPressed: _loading ? null : _upload,
                    ),
                  ],
                ),
              ),
            ),
          if (_loading && listing != null) const LinearProgressIndicator(minHeight: 2),
          const Divider(height: 1),
          Expanded(
            child: RefreshIndicator(
              onRefresh: () => _load(_currentPath),
              child: _buildBody(theme, listing, canWrite: canWrite, isRootList: isRootList),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildBody(
    ThemeData theme,
    FileListing? listing, {
    required bool canWrite,
    required bool isRootList,
  }) {
    if (_loading && listing == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (_error != null && listing == null) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: [
          const SizedBox(height: 64),
          Icon(Icons.error_outline, size: 40, color: theme.colorScheme.onSurfaceVariant),
          const SizedBox(height: 12),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 24),
            child: Text(_error!, textAlign: TextAlign.center),
          ),
          Center(
            child: TextButton(onPressed: () => _load(_currentPath), child: const Text(S.retry)),
          ),
        ],
      );
    }
    if (listing == null || listing.entries.isEmpty) {
      return ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: [
          const SizedBox(height: 64),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 24),
            child: Text(
              isRootList ? S.noAllowedRoots : S.emptyFolder,
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium,
            ),
          ),
        ],
      );
    }

    final sorted = foldersFirst(listing.entries);
    return ListView.builder(
      physics: const AlwaysScrollableScrollPhysics(),
      itemCount: sorted.length + (listing.truncated ? 1 : 0) + (_error != null ? 1 : 0),
      itemBuilder: (context, index) {
        var offset = index;
        if (_error != null) {
          if (offset == 0) {
            return Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
              child: Text(
                _error!,
                style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.error),
              ),
            );
          }
          offset--;
        }
        if (listing.truncated) {
          if (offset == 0) {
            return Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
              child: Text(S.filesTruncated, style: theme.textTheme.bodySmall),
            );
          }
          offset--;
        }
        final entry = sorted[offset];
        return _FileEntryTile(
          key: ValueKey('file-entry-${entry.path}'),
          entry: entry,
          isRoot: isRootList,
          canWrite: canWrite,
          onOpenFolder: () => _load(entry.path),
          onOpenFile: () => _openFile(entry),
          onDownload: () => _download(entry),
          onDelete: () => _deleteEntry(entry),
        );
      },
    );
  }
}

class _FileEntryTile extends StatelessWidget {
  const _FileEntryTile({
    super.key,
    required this.entry,
    required this.isRoot,
    required this.canWrite,
    required this.onOpenFolder,
    required this.onOpenFile,
    required this.onDownload,
    required this.onDelete,
  });

  final FileEntry entry;
  final bool isRoot;
  final bool canWrite;
  final VoidCallback onOpenFolder;
  final VoidCallback onOpenFile;
  final VoidCallback onDownload;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    if (entry.isBlocked) {
      final muted = colors.onSurface.withValues(alpha: 0.42);
      return ListTile(
        leading: Icon(
          entry.isFolder ? Icons.folder_off_outlined : Icons.lock_outline,
          color: muted,
        ),
        title: Text(
          entry.name,
          style: theme.textTheme.bodyLarge?.copyWith(color: muted),
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: Text(
          S.blockedReason(entry.blocked!),
          style: theme.textTheme.bodySmall?.copyWith(color: muted),
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        onTap: null,
      );
    }

    final icon = entry.isFolder
        ? (isRoot ? Icons.folder_special_outlined : Icons.folder_outlined)
        : Icons.description_outlined;
    final subtitleParts = isRoot
        ? [entry.path]
        : [
            if (!entry.isFolder && entry.size != null) formatBytes(entry.size),
            if (entry.modifiedAt != null) formatTimestamp(entry.modifiedAt!),
            if (entry.hidden) S.hiddenEntry,
            if (entry.link) S.linkEntry,
          ];
    final subtitleText = subtitleParts.join(' · ');

    final Widget? trailing;
    if (entry.isFolder) {
      trailing = canWrite && !isRoot
          ? IconButton(
              tooltip: S.delete,
              icon: const Icon(Icons.delete_outline),
              onPressed: onDelete,
            )
          : const Icon(Icons.chevron_right);
    } else if (canWrite) {
      trailing = PopupMenuButton<String>(
        onSelected: (choice) => switch (choice) {
          'download' => onDownload(),
          _ => onDelete(),
        },
        itemBuilder: (_) => const [
          PopupMenuItem(value: 'download', child: Text(S.download)),
          PopupMenuItem(value: 'delete', child: Text(S.delete)),
        ],
      );
    } else {
      trailing = IconButton(
        tooltip: S.download,
        icon: const Icon(Icons.download_outlined),
        onPressed: onDownload,
      );
    }

    return ListTile(
      leading: Icon(icon),
      title: Text(
        entry.name,
        style: entry.hidden
            ? theme.textTheme.bodyLarge?.copyWith(color: colors.onSurfaceVariant)
            : null,
        overflow: TextOverflow.ellipsis,
      ),
      subtitle: subtitleText.isEmpty
          ? null
          : Text(subtitleText, maxLines: 1, overflow: TextOverflow.ellipsis),
      trailing: trailing,
      onTap: entry.isFolder ? onOpenFolder : onOpenFile,
    );
  }
}

Future<void> _safeCloseUpload(FileTransferPlatform platform, String id) async {
  try {
    await platform.closeUploadSource(id);
  } catch (_) {}
}
