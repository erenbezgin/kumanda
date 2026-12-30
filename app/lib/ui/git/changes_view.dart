/// The "Changes" tab of a session: the repository's uncommitted changes and
/// its commits (read-only). Commits made while a session worked in the
/// repository carry that session's agent.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/git_models.dart';
import '../../protocol/jsonrpc.dart';
import '../../state/bridge_store.dart';
import '../../state/projects.dart';
import '../../state/providers.dart';
import '../format.dart';
import '../widgets/diff_view.dart';
import '../start_task.dart';
import '../theme.dart';
import 'commit_screen.dart';
import 'diff_screens.dart';

const _pageSize = 30;

class ChangesView extends ConsumerStatefulWidget {
  const ChangesView({super.key, required this.path, this.sessionId});

  /// The session's folder; the bridge finds the repository it belongs to.
  final String path;
  final String? sessionId;

  @override
  ConsumerState<ChangesView> createState() => _ChangesViewState();
}

class _ChangesViewState extends ConsumerState<ChangesView> with AutomaticKeepAliveClientMixin {
  GitStatus? _status;
  final List<GitCommit> _commits = [];
  bool _hasMore = false;
  bool _loading = false;
  bool _loadingMore = false;
  bool _notARepo = false;
  String? _error;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    if (!mounted || !ref.read(bridgeStatusProvider).isConnected) return; // retried on reconnect
    setState(() {
      _loading = true;
      _error = null;
    });
    final store = ref.read(bridgeStoreProvider.notifier);
    try {
      final results = await Future.wait([store.gitStatus(widget.path), store.gitLog(widget.path, limit: _pageSize)]);
      if (!mounted) return;
      final log = results[1] as GitLogPage;
      setState(() {
        _status = results[0] as GitStatus;
        _commits
          ..clear()
          ..addAll(log.commits);
        _hasMore = log.hasMore;
        _notARepo = false;
      });
    } on RpcException catch (e) {
      if (mounted) {
        setState(() {
          _notARepo = e.code == RpcErrorCode.notARepository;
          _error = _notARepo ? null : errorText(e);
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _loadMore() async {
    setState(() => _loadingMore = true);
    try {
      final page = await ref
          .read(bridgeStoreProvider.notifier)
          .gitLog(widget.path, limit: _pageSize, skip: _commits.length);
      if (mounted) {
        setState(() {
          _commits.addAll(page.commits);
          _hasMore = page.hasMore;
        });
      }
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  Future<void> _newCommit(GitStatus status) async {
    final done = await Navigator.of(context).push<bool>(
      MaterialPageRoute<bool>(builder: (_) => NewCommitScreen(path: widget.path, status: status)),
    );
    if (mounted) await _load();
    if ((done ?? false) && mounted) setState(() {});
  }

  Future<void> _removeCopy() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(S.copyRemove),
        content: Text(S.copyRemoveQuestion),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text(S.delete)),
        ],
      ),
    );
    if (!(confirmed ?? false) || !mounted) return;
    try {
      await ref.read(bridgeStoreProvider.notifier).gitWorktreeRemove(widget.path);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(S.copyRemoved)));
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  void _openFile(GitFileChange file) => Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => FileDiffScreen(repoPath: widget.path, path: file.path),
    ),
  );

  void _openCommit(GitCommit commit) => Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => CommitScreen(repoPath: widget.path, commit: commit, currentSession: widget.sessionId),
    ),
  );

  @override
  Widget build(BuildContext context) {
    super.build(context);
    ref.listen(bridgeStatusProvider, (previous, next) {
      if (next.isConnected && !(previous?.isConnected ?? false) && _status == null) _load();
    });
    // A finished turn may have changed files or committed: look again.
    ref.listen(bridgeStoreProvider.select((s) => s.sessions[widget.sessionId]?.state), (previous, next) {
      if (previous != null && previous != next && _status != null) _load();
    });
    final theme = Theme.of(context);
    final status = _status;
    final canWrite = ref.watch(bridgeStoreProvider.select((s) => s.features.files.write));

    final Widget content;
    if (_notARepo) {
      content = _message(theme, Icons.folder_off_outlined, S.notARepository);
    } else if (_error != null && status == null) {
      content = _message(theme, Icons.error_outline, '${S.gitLoadFailed} $_error', retry: true);
    } else if (status == null) {
      content = _loading
          ? const Center(child: CircularProgressIndicator())
          : _message(theme, Icons.cloud_off, S.errorNotConnected, retry: true);
    } else {
      content = ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        children: [
          if (_loading) const LinearProgressIndicator(minHeight: 2),
          _BranchHeader(status: status),
          if (isSeparateCopy(widget.path))
            _SeparateCopyCard(
              dirty: !status.clean,
              onBringBack: status.branch == null
                  ? null
                  : () => startFromSheet(
                      context,
                      ref,
                      folder: projectFolder(widget.path),
                      firstPrompt: S.copyMergePrompt(status.branch!),
                    ),
              onRemove: _removeCopy,
            ),
          _SectionTitle(S.uncommittedChanges(status.files.length)),
          if (!status.clean)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
              child: canWrite
                  ? FilledButton.tonalIcon(
                      onPressed: () => _newCommit(status),
                      icon: const Icon(Icons.check),
                      label: Text(S.commitTitle),
                    )
                  : Text(S.commitSwitchedOff, style: theme.textTheme.bodySmall),
            ),
          if (status.clean)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Text(S.noUncommittedChanges, style: theme.textTheme.bodyMedium),
            ),
          for (final file in status.files)
            DiffFileTile(
              key: ValueKey('change-${file.path}'),
              path: file.path,
              kind: file.kind,
              additions: file.additions,
              deletions: file.deletions,
              oldPath: file.oldPath,
              binary: file.binary,
              staged: file.staged,
              onTap: file.kind == 'deleted' && file.binary ? null : () => _openFile(file),
            ),
          if (status.truncated)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Text(S.statusTruncated, style: theme.textTheme.bodySmall),
            ),
          const _SectionTitle(S.commitsTitle),
          if (_commits.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Text(S.noCommits, style: theme.textTheme.bodyMedium),
            ),
          for (final commit in _commits)
            _CommitTile(
              key: ValueKey(commit.hash),
              commit: commit,
              currentSession: widget.sessionId,
              onTap: () => _openCommit(commit),
            ),
          if (_hasMore)
            Padding(
              padding: const EdgeInsets.all(8),
              child: Center(
                child: _loadingMore
                    ? const CircularProgressIndicator()
                    : TextButton.icon(
                        onPressed: _loadMore,
                        icon: const Icon(Icons.expand_more),
                        label: const Text(S.olderCommits),
                      ),
              ),
            ),
          const SizedBox(height: 24),
        ],
      );
    }
    return RefreshIndicator(onRefresh: _load, child: content);
  }

  Widget _message(ThemeData theme, IconData icon, String text, {bool retry = false}) => ListView(
    physics: const AlwaysScrollableScrollPhysics(),
    children: [
      const SizedBox(height: 64),
      Icon(icon, size: 40, color: theme.colorScheme.onSurfaceVariant),
      const SizedBox(height: 12),
      Padding(
        padding: const EdgeInsets.symmetric(horizontal: 24),
        child: Text(text, textAlign: TextAlign.center, style: theme.textTheme.bodyMedium),
      ),
      if (retry)
        Center(
          child: TextButton(onPressed: _load, child: const Text(S.retry)),
        ),
    ],
  );
}

class _BranchHeader extends StatelessWidget {
  const _BranchHeader({required this.status});

  final GitStatus status;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final branch = status.branch ?? (status.detached ? '${S.detachedHead} ${status.head ?? ''}' : '—');
    final tracking = S.aheadBehind(status.ahead, status.behind);
    return ListTile(
      leading: const Icon(Icons.account_tree_outlined),
      title: Text(branch),
      subtitle: Text(
        [?status.upstream, if (tracking.isNotEmpty) tracking, status.root].join(' · '),
        style: theme.textTheme.bodySmall,
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
    );
  }
}

/// For an agent's separate copy: how its work gets back, and how to clean up.
class _SeparateCopyCard extends StatelessWidget {
  const _SeparateCopyCard({required this.dirty, required this.onBringBack, required this.onRemove});

  final bool dirty;
  final VoidCallback? onBringBack;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final color = StatusColors.of(context).working;
    return Card(
      elevation: 0,
      color: color.surface,
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 8, 4),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(dirty ? S.copyDirty : S.copyExplain),
            Wrap(
              alignment: WrapAlignment.end,
              children: [
                TextButton(onPressed: dirty ? null : onRemove, child: Text(S.copyRemove)),
                TextButton(onPressed: dirty ? null : onBringBack, child: Text(S.copyBringBack)),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text);

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
    child: Text(text, style: Theme.of(context).textTheme.titleSmall),
  );
}

class _CommitTile extends StatelessWidget {
  const _CommitTile({super.key, required this.commit, required this.currentSession, required this.onTap});

  final GitCommit commit;
  final String? currentSession;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final when = commit.committedAt;
    return ListTile(
      onTap: onTap,
      title: Text(commit.subject, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Padding(
        padding: const EdgeInsets.only(top: 2),
        child: Wrap(
          spacing: 8,
          runSpacing: 2,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(
              [
                commit.shortHash,
                commit.author,
                if (when != null) relativeTime(when, DateTime.now()),
                S.fileCount(commit.files),
              ].join(' · '),
              style: theme.textTheme.bodySmall,
            ),
            LineCounts(additions: commit.additions, deletions: commit.deletions),
            CommitSessionBadges(commit: commit, currentSession: currentSession),
          ],
        ),
      ),
    );
  }
}
