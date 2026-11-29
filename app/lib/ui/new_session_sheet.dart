/// Bottom sheet for starting a session: pick the agent and a folder inside
/// the bridge's allowed_roots (browsed with `folders/list`). Pops with the
/// new session id.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import 'format.dart';

class NewSessionSheet extends ConsumerStatefulWidget {
  const NewSessionSheet({super.key});

  @override
  ConsumerState<NewSessionSheet> createState() => _NewSessionSheetState();
}

class _NewSessionSheetState extends ConsumerState<NewSessionSheet> {
  late String _agent;
  FolderListing? _listing;
  bool _loading = false;
  bool _starting = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _agent = ref.read(bridgeStoreProvider).agents.first;
    _open(null);
  }

  Future<void> _open(String? path) async {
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

  Future<void> _start(String cwd) async {
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final sessionId = await ref.read(bridgeStoreProvider.notifier).newSession(cwd: cwd, agent: _agent);
      if (mounted) Navigator.of(context).pop(sessionId);
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final agents = ref.watch(bridgeStoreProvider.select((s) => s.agents));
    final listing = _listing;
    final path = listing?.path;
    return SizedBox(
      height: MediaQuery.sizeOf(context).height * 0.85,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(S.newSessionTitle, style: theme.textTheme.titleLarge),
            const SizedBox(height: 16),
            Text(S.agentLabel, style: theme.textTheme.labelLarge),
            const SizedBox(height: 8),
            SegmentedButton<String>(
              segments: [for (final agent in agents) ButtonSegment(value: agent, label: Text(S.agentName(agent)))],
              selected: {_agent},
              onSelectionChanged: _starting ? null : (selection) => setState(() => _agent = selection.single),
            ),
            const SizedBox(height: 16),
            Text(S.folderLabel, style: theme.textTheme.labelLarge),
            const SizedBox(height: 4),
            Text(path ?? S.allowedFolders, style: theme.textTheme.bodyMedium),
            if (listing != null && !listing.isRootList)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _loading || _starting ? null : () => _open(listing.parent),
                  icon: const Icon(Icons.arrow_upward),
                  label: Text(listing.parent != null ? S.upOneFolder : S.backToRoots),
                ),
              ),
            const Divider(),
            Expanded(child: _folderList(theme, listing)),
            if (listing?.truncated ?? false) Text(S.foldersTruncated, style: theme.textTheme.bodySmall),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(_error!, style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.error)),
              ),
            const SizedBox(height: 8),
            FilledButton.icon(
              onPressed: path != null && !_starting && !_loading ? () => _start(path) : null,
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
              icon: _starting
                  ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.play_arrow),
              label: Text(
                _starting
                    ? S.startingSession
                    : path == null
                    ? S.pickFolderFirst
                    : S.startHere,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _folderList(ThemeData theme, FolderListing? listing) {
    if (_loading && listing == null) return const Center(child: CircularProgressIndicator());
    if (listing == null) {
      return Center(child: TextButton(onPressed: () => _open(null), child: const Text(S.retry)));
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
              leading: Icon(listing.isRootList ? Icons.folder_special_outlined : Icons.folder_outlined),
              title: Text(folder.name),
              subtitle: listing.isRootList ? Text(folder.path) : null,
              trailing: const Icon(Icons.chevron_right),
              enabled: !_starting,
              onTap: _loading ? null : () => _open(folder.path),
            );
          },
        ),
        if (_loading) const LinearProgressIndicator(),
      ],
    );
  }
}
