/// Committing from the phone: pick the files, say what changed. Exactly the
/// ticked files go in, and nothing leaves the PC.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/git_models.dart';
import '../../protocol/jsonrpc.dart';
import '../../state/bridge_store.dart';
import '../../state/providers.dart';
import '../format.dart';
import '../widgets/composer.dart';
import '../widgets/connection_banner.dart';
import '../widgets/diff_view.dart';
import 'diff_screens.dart';

class NewCommitScreen extends ConsumerStatefulWidget {
  const NewCommitScreen({super.key, required this.path, required this.status});

  final String path;

  /// What the user saw; the bridge refuses if the project moved on since.
  final GitStatus status;

  @override
  ConsumerState<NewCommitScreen> createState() => _NewCommitScreenState();
}

class _NewCommitScreenState extends ConsumerState<NewCommitScreen> {
  final _message = TextEditingController();
  late final Set<String> _chosen = {for (final file in widget.status.files) if (file.kind != 'conflicted') file.path};
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _message.dispose();
    super.dispose();
  }

  Future<void> _commit() async {
    if (_message.text.trim().isEmpty) {
      setState(() => _error = S.commitNeedsMessage);
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final commit = await ref
          .read(bridgeStoreProvider.notifier)
          .gitCommit(
            widget.path,
            files: [for (final file in widget.status.files) if (_chosen.contains(file.path)) file.path],
            message: _message.text.trim(),
            head: widget.status.head,
          );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(S.commitDone(commit.shortHash))));
      Navigator.of(context).pop(true);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        // Names the file, which the general text cannot.
        _error = e is RpcException && e.code == RpcErrorCode.fileBlocked && e.message.isNotEmpty
            ? e.message
            : errorText(e);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final files = widget.status.files;
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    return Scaffold(
      appBar: AppBar(title: Text(S.commitTitle)),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: ListView(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
                  child: Text(S.commitExplain, style: theme.textTheme.bodySmall),
                ),
                CheckboxListTile(
                  controlAffinity: ListTileControlAffinity.leading,
                  tristate: true,
                  title: Text(S.commitFiles(_chosen.length, files.length)),
                  value: _chosen.isEmpty ? false : (_chosen.length == files.length ? true : null),
                  onChanged: _saving
                      ? null
                      : (_) => setState(() {
                          final all = _chosen.length == files.length;
                          _chosen.clear();
                          if (!all) _chosen.addAll(files.map((f) => f.path));
                        }),
                ),
                const Divider(height: 1),
                for (final file in files)
                  CheckboxListTile(
                    key: ValueKey('commit-${file.path}'),
                    controlAffinity: ListTileControlAffinity.leading,
                    title: Text(folderName(file.path)),
                    subtitle: Text(file.path, maxLines: 2, overflow: TextOverflow.ellipsis),
                    secondary: InkWell(
                      onTap: () => Navigator.of(context).push(
                        MaterialPageRoute<void>(
                          builder: (_) => FileDiffScreen(repoPath: widget.path, path: file.path),
                        ),
                      ),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: LineCounts(additions: file.additions, deletions: file.deletions),
                      ),
                    ),
                    value: _chosen.contains(file.path),
                    onChanged: _saving
                        ? null
                        : (value) => setState(
                            () => value ?? false ? _chosen.add(file.path) : _chosen.remove(file.path),
                          ),
                  ),
              ],
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
              child: Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            ),
          Composer(
            controller: _message,
            hint: S.commitMessageHint,
            busy: _saving,
            canSend: connected && _chosen.isNotEmpty,
            onSend: _commit,
            sendLabel: S.commitButton,
          ),
        ],
      ),
    );
  }
}
