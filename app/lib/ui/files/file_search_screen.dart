/// Search screen for finding files by name or content under a folder.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';
import '../../state/bridge_store.dart';
import '../../state/providers.dart';
import '../format.dart';
import '../widgets/connection_banner.dart';
import 'file_editor_screen.dart';

/// Pops with a folder path when the user taps a folder match; opens file matches directly.
class FileSearchScreen extends ConsumerStatefulWidget {
  const FileSearchScreen({super.key, required this.rootPath});

  final String rootPath;

  @override
  ConsumerState<FileSearchScreen> createState() => _FileSearchScreenState();
}

class _FileSearchScreenState extends ConsumerState<FileSearchScreen> {
  final _queryController = TextEditingController();
  FileSearchScope _scope = FileSearchScope.name;
  bool _caseSensitive = false;
  bool _searching = false;
  int _searchSeq = 0;
  FileSearchResult? _result;
  String? _error;

  @override
  void dispose() {
    _queryController.dispose();
    super.dispose();
  }

  String _displayPath(String fullPath) {
    final root = widget.rootPath;
    final prefix = root.endsWith(r'\') || root.endsWith('/') ? root : '$root\\';
    if (fullPath.toLowerCase().startsWith(prefix.toLowerCase())) {
      return fullPath.substring(prefix.length);
    }
    return fullPath;
  }

  Future<void> _search() async {
    final query = _queryController.text;
    if (query.isEmpty || query.length > 200) {
      setState(() => _error = S.searchPromptEmpty);
      return;
    }
    if (!ref.read(bridgeStatusProvider).isConnected) {
      setState(() => _error = S.errorNotConnected);
      return;
    }
    final seq = ++_searchSeq;
    setState(() {
      _searching = true;
      _error = null;
    });
    try {
      final result = await ref
          .read(bridgeStoreProvider.notifier)
          .filesSearch(
            widget.rootPath,
            query,
            scope: _scope,
            caseSensitive: _caseSensitive,
          );
      if (!mounted || seq != _searchSeq) return;
      setState(() => _result = result);
    } catch (e) {
      if (!mounted || seq != _searchSeq) return;
      setState(() => _error = errorText(e));
    } finally {
      if (mounted && seq == _searchSeq) {
        setState(() => _searching = false);
      }
    }
  }

  Future<void> _openMatch(FileSearchMatch match) async {
    try {
      final stat = await ref.read(bridgeStoreProvider.notifier).filesStat(match.path);
      if (!mounted) return;
      if (stat.isFolder) {
        Navigator.of(context).pop(match.path);
      } else {
        await Navigator.of(context).push(
          MaterialPageRoute<bool>(builder: (_) => FileEditorScreen(path: match.path)),
        );
      }
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result;
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(S.fileSearchTitle),
            Text(
              widget.rootPath,
              style: theme.textTheme.bodySmall,
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ),
      ),
      body: Column(
        children: [
          const ConnectionBanner(),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        key: const ValueKey('file-search-input'),
                        controller: _queryController,
                        autofocus: true,
                        textInputAction: TextInputAction.search,
                        decoration: const InputDecoration(
                          hintText: S.searchHint,
                          prefixIcon: Icon(Icons.search),
                          isDense: true,
                        ),
                        onSubmitted: (_) => _search(),
                      ),
                    ),
                    const SizedBox(width: 8),
                    FilledButton(
                      key: const ValueKey('file-search-submit'),
                      onPressed: _searching ? null : _search,
                      child: const Text(S.searchAction),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    SegmentedButton<FileSearchScope>(
                      segments: const [
                        ButtonSegment(
                          value: FileSearchScope.name,
                          label: Text(S.searchInName),
                        ),
                        ButtonSegment(
                          value: FileSearchScope.content,
                          label: Text(S.searchInContent),
                        ),
                      ],
                      selected: {_scope},
                      onSelectionChanged: (selection) =>
                          setState(() => _scope = selection.first),
                    ),
                    FilterChip(
                      label: const Text(S.searchCaseSensitive),
                      selected: _caseSensitive,
                      onSelected: (value) => setState(() => _caseSensitive = value),
                    ),
                  ],
                ),
              ],
            ),
          ),
          if (_searching) const LinearProgressIndicator(minHeight: 2),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Text(
                _error!,
                style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.error),
              ),
            ),
          const Divider(height: 1),
          Expanded(child: _buildResults(theme, result)),
        ],
      ),
    );
  }

  Widget _buildResults(ThemeData theme, FileSearchResult? result) {
    if (result == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Text(
            S.searchPromptEmpty,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodyMedium,
          ),
        ),
      );
    }
    if (result.matches.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Text(
            result.truncated
                ? (result.reason == null
                      ? S.searchTruncated
                      : S.searchTruncatedWithReason(result.reason!))
                : S.searchNoMatches,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodyMedium,
          ),
        ),
      );
    }
    final showBanner = result.truncated;
    return ListView.builder(
      itemCount: result.matches.length + (showBanner ? 1 : 0),
      itemBuilder: (context, index) {
        if (showBanner && index == 0) {
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 4),
            child: Text(
              result.reason == null
                  ? S.searchTruncated
                  : S.searchTruncatedWithReason(result.reason!),
              style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.tertiary),
            ),
          );
        }
        final match = result.matches[showBanner ? index - 1 : index];
        final lineLabel = match.line == null ? null : S.searchLine(match.line!);
        final name = folderName(match.path), shown = _displayPath(match.path);
        // Directly in the searched folder the relative path is just the name again.
        final sub = [if (shown != name) shown, ?lineLabel].join(' · ');
        return ListTile(
          key: ValueKey('search-match-${match.path}-${match.line ?? 0}'),
          leading: const Icon(Icons.description_outlined),
          title: Text(name, overflow: TextOverflow.ellipsis),
          subtitle: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (sub.isNotEmpty) Text(sub, maxLines: 1, overflow: TextOverflow.ellipsis),
              if (match.preview != null && match.preview!.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 2),
                  child: Text(
                    match.preview!,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
                  ),
                ),
            ],
          ),
          onTap: () => _openMatch(match),
        );
      },
    );
  }
}
