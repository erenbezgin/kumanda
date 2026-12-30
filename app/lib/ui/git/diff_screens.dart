/// One commit's files, and one file's colored diff.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/git_models.dart';
import '../../state/bridge_store.dart';
import '../format.dart';
import '../widgets/agent_style.dart';
import '../widgets/diff_view.dart';

String _fileName(String path) => path.split('/').last;

/// A file of a diff: kind icon, name, folder, +/- counts.
class DiffFileTile extends StatelessWidget {
  const DiffFileTile({
    super.key,
    required this.path,
    required this.kind,
    required this.additions,
    required this.deletions,
    this.oldPath,
    this.binary = false,
    this.staged = false,
    this.onTap,
  });

  final String path;
  final String kind;
  final int additions;
  final int deletions;
  final String? oldPath;
  final bool binary;
  final bool staged;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final style = changeKindStyle(kind, brightness: Theme.of(context).brightness);
    final folder = path.contains('/') ? path.substring(0, path.lastIndexOf('/')) : '';
    final details = [
      S.changeKind(kind),
      if (staged) S.staged,
      if (oldPath != null && oldPath != path) S.renamedFrom(oldPath!),
      if (folder.isNotEmpty) folder,
    ].join(' · ');
    return ListTile(
      dense: true,
      leading: Icon(style.icon, color: style.color),
      title: Text(_fileName(path), overflow: TextOverflow.ellipsis),
      subtitle: Text(details, maxLines: 2, overflow: TextOverflow.ellipsis),
      trailing: LineCounts(additions: additions, deletions: deletions, binary: binary),
      onTap: onTap,
    );
  }
}

/// Agent avatars of the sessions that were open when a commit was made.
class CommitSessionBadges extends StatelessWidget {
  const CommitSessionBadges({super.key, required this.commit, this.currentSession});

  final GitCommit commit;
  final String? currentSession;

  @override
  Widget build(BuildContext context) {
    if (commit.sessions.isEmpty) return const SizedBox.shrink();
    final agents = {for (final s in commit.sessions) s.agent};
    final mine = commit.sessions.any((s) => s.sessionId == currentSession);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        for (final agent in agents)
          Padding(padding: const EdgeInsets.only(right: 2), child: AgentAvatar(agent, size: 20)),
        if (mine)
          Padding(
            padding: const EdgeInsets.only(left: 4),
            child: Text(S.thisSession, style: Theme.of(context).textTheme.labelSmall),
          ),
      ],
    );
  }
}

class CommitScreen extends ConsumerStatefulWidget {
  const CommitScreen({super.key, required this.repoPath, required this.commit, this.currentSession});

  final String repoPath;
  final GitCommit commit;
  final String? currentSession;

  @override
  ConsumerState<CommitScreen> createState() => _CommitScreenState();
}

class _CommitScreenState extends ConsumerState<CommitScreen> {
  GitDiff? _diff;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final diff = await ref.read(bridgeStoreProvider.notifier).gitDiff(widget.repoPath, commit: widget.commit.hash);
      if (mounted) setState(() => _diff = diff);
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final commit = _diff?.commit ?? widget.commit;
    final state = ref.watch(bridgeStoreProvider);
    final agents = {for (final s in commit.sessions) state.agent(s.agent)?.title ?? S.agentName(s.agent)};
    final diff = _diff;
    return Scaffold(
      appBar: AppBar(title: Text(commit.shortHash)),
      body: ListView(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: SelectableText(commit.subject, style: theme.textTheme.titleMedium),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Text(
              [
                commit.author,
                if (commit.committedAt != null) formatTimestamp(commit.committedAt!),
                S.fileCount(commit.files),
                if (commit.isMerge) S.mergeCommit,
              ].join(' · '),
              style: theme.textTheme.bodySmall,
            ),
          ),
          if (agents.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
              child: Row(
                children: [
                  CommitSessionBadges(commit: commit, currentSession: widget.currentSession),
                  const SizedBox(width: 8),
                  Expanded(child: Text(S.madeDuring(agents.join(', ')), style: theme.textTheme.bodySmall)),
                ],
              ),
            ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
            child: LineCounts(additions: commit.additions, deletions: commit.deletions),
          ),
          const Divider(),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                children: [
                  Text(_error!),
                  TextButton(onPressed: _load, child: const Text(S.retry)),
                ],
              ),
            )
          else if (diff == null)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            )
          else ...[
            if (diff.truncated)
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16),
                child: Text(S.diffTruncated, style: theme.textTheme.bodySmall),
              ),
            for (final file in diff.files)
              DiffFileTile(
                path: file.path,
                kind: file.status,
                additions: file.additions,
                deletions: file.deletions,
                oldPath: file.oldPath,
                binary: file.binary,
                onTap: () => Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) =>
                        FileDiffScreen(repoPath: widget.repoPath, path: file.path, commit: commit.hash, file: file),
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }
}

/// One file's diff: of [commit], or of the working tree when it is null.
/// Uses [file] when it already holds the hunks, otherwise asks the bridge.
class FileDiffScreen extends ConsumerStatefulWidget {
  const FileDiffScreen({super.key, required this.repoPath, required this.path, this.commit, this.file});

  final String repoPath;
  final String path;
  final String? commit;
  final GitDiffFile? file;

  @override
  ConsumerState<FileDiffScreen> createState() => _FileDiffScreenState();
}

class _FileDiffScreenState extends ConsumerState<FileDiffScreen> {
  GitDiffFile? _file;
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _file = widget.file;
    if (_file == null) _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final diff = await ref
          .read(bridgeStoreProvider.notifier)
          .gitDiff(widget.repoPath, commit: widget.commit, file: widget.path);
      if (mounted) {
        setState(
          () => _file = diff.files.isEmpty
              ? GitDiffFile(path: widget.path, status: 'modified')
              : diff.files.firstWhere((f) => f.path == widget.path, orElse: () => diff.files.first),
        );
      }
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final file = _file;
    final Widget body;
    if (_error != null) {
      body = Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_error!, textAlign: TextAlign.center),
            TextButton(onPressed: _load, child: const Text(S.retry)),
          ],
        ),
      );
    } else if (file == null || _loading) {
      body = const Center(child: CircularProgressIndicator());
    } else if (file.patch == null || file.patch!.isEmpty || file.binary) {
      body = DiffPlaceholder(file: file, onLoad: _load);
    } else {
      body = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (file.truncated)
            Padding(
              padding: const EdgeInsets.all(8),
              child: Text(S.diffTruncated, style: theme.textTheme.bodySmall),
            ),
          Expanded(child: DiffLinesView(patch: file.patch!)),
        ],
      );
    }
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_fileName(widget.path), overflow: TextOverflow.ellipsis),
            Text(
              [widget.commit?.substring(0, 7) ?? S.workingTree, widget.path].join(' · '),
              style: theme.textTheme.bodySmall,
              overflow: TextOverflow.ellipsis,
            ),
          ],
        ),
        actions: [
          if (file != null)
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: Center(
                child: LineCounts(additions: file.additions, deletions: file.deletions, binary: file.binary),
              ),
            ),
        ],
      ),
      body: body,
    );
  }
}
