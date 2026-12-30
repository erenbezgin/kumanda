/// Bottom sheet that picks a terminal start folder from the bridge's allowed roots.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import '../../state/bridge_store.dart';
import '../format.dart';

Future<String?> showTerminalFolderPicker(BuildContext context) => _show(
  context,
  const _TerminalFolderPickerSheet(
    title: S.terminalPickFolderTitle,
    note: S.terminalPickFolderNote,
    icon: Icons.terminal,
    action: S.terminalOpenHere,
  ),
);

/// Any folder inside the allowed ones.
Future<String?> showFolderPicker(BuildContext context) => _show(
  context,
  _TerminalFolderPickerSheet(title: S.pickFolderTitle, icon: Icons.check, action: S.pickThisFolder),
);

Future<String?> _show(BuildContext context, Widget sheet) =>
    showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => sheet,
    );

class _TerminalFolderPickerSheet extends ConsumerStatefulWidget {
  const _TerminalFolderPickerSheet({required this.title, required this.icon, required this.action, this.note});

  final String title;
  final String? note;
  final IconData icon;
  final String action;

  @override
  ConsumerState<_TerminalFolderPickerSheet> createState() =>
      _TerminalFolderPickerSheetState();
}

class _TerminalFolderPickerSheetState extends ConsumerState<_TerminalFolderPickerSheet> {
  FolderListing? _listing;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load(null);
  }

  Future<void> _load(String? path) async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final listing = await ref.read(bridgeStoreProvider.notifier).listFolders(path);
      if (mounted) setState(() => _listing = listing);
    } catch (e) {
      if (mounted) setState(() => _error = '${S.foldersFailed} ${errorText(e)}');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final listing = _listing;
    final path = listing?.path;
    return SizedBox(
      height: MediaQuery.sizeOf(context).height * 0.75,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(widget.title, style: theme.textTheme.titleLarge),
            if (widget.note case final note?) ...[
              const SizedBox(height: 6),
              Text(
                note,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
            const SizedBox(height: 12),
            Text(path ?? S.allowedFolders, style: theme.textTheme.bodyMedium),
            if (listing != null && !listing.isRootList)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _loading ? null : () => _load(listing.parent),
                  icon: const Icon(Icons.arrow_upward),
                  label: Text(listing.parent != null ? S.upOneFolder : S.backToRoots),
                ),
              ),
            const Divider(),
            Expanded(child: _folderList(theme, listing)),
            if (listing?.truncated ?? false)
              Text(S.foldersTruncated, style: theme.textTheme.bodySmall),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(
                  _error!,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            const SizedBox(height: 8),
            FilledButton.icon(
              onPressed: path != null && !_loading
                  ? () => Navigator.of(context).pop(path)
                  : null,
              icon: Icon(widget.icon),
              label: Text(path == null ? S.pickFolderFirst : widget.action),
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
            ),
          ],
        ),
      ),
    );
  }

  Widget _folderList(ThemeData theme, FolderListing? listing) {
    if (_loading && listing == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (listing == null) {
      return Center(
        child: TextButton(onPressed: () => _load(null), child: const Text(S.retry)),
      );
    }
    if (listing.folders.isEmpty) {
      return Center(
        child: Text(
          listing.isRootList ? S.noAllowedRoots : S.noSubfolders,
          textAlign: TextAlign.center,
          style: theme.textTheme.bodyMedium,
        ),
      );
    }
    return Stack(
      children: [
        ListView.builder(
          itemCount: listing.folders.length,
          itemBuilder: (context, index) {
            final folder = listing.folders[index];
            return ListTile(
              leading: Icon(
                listing.isRootList
                    ? Icons.folder_special_outlined
                    : Icons.folder_outlined,
              ),
              title: Text(folder.name),
              subtitle: listing.isRootList ? Text(folder.path) : null,
              trailing: const Icon(Icons.chevron_right),
              onTap: _loading ? null : () => _load(folder.path),
            );
          },
        ),
        if (_loading) const LinearProgressIndicator(),
      ],
    );
  }
}
