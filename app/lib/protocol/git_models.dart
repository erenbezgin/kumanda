/// Typed views of the bridge's read-only git methods (bridge/SCHEMA.md §3.1).
library;

import 'json.dart';

/// A working tree change from `git/status`.
class GitFileChange {
  const GitFileChange({
    required this.path,
    required this.kind,
    this.oldPath,
    this.index = '.',
    this.worktree = '.',
    this.additions = 0,
    this.deletions = 0,
    this.binary = false,
  });

  factory GitFileChange.fromJson(Json json) => GitFileChange(
    path: reqString(json, 'path'),
    kind: optString(json, 'kind') ?? 'modified',
    oldPath: optString(json, 'oldPath'),
    index: optString(json, 'index') ?? '.',
    worktree: optString(json, 'worktree') ?? '.',
    additions: optInt(json, 'additions') ?? 0,
    deletions: optInt(json, 'deletions') ?? 0,
    binary: optBool(json, 'binary') ?? false,
  );

  final String path;

  /// modified, added, deleted, renamed, copied, typechange, conflicted, untracked.
  final String kind;
  final String? oldPath;
  final String index;
  final String worktree;
  final int additions;
  final int deletions;
  final bool binary;

  /// Staged in the index (the change is not only in the working tree).
  bool get staged => index != '.' && index != '?';
}

class GitStatus {
  const GitStatus({
    required this.root,
    required this.files,
    this.branch,
    this.head,
    this.upstream,
    this.ahead = 0,
    this.behind = 0,
    this.detached = false,
    this.truncated = false,
  });

  factory GitStatus.fromJson(Json json) => GitStatus(
    root: optString(json, 'root') ?? '',
    files: [for (final file in optList(json, 'files')) GitFileChange.fromJson(asJson(file, 'file'))],
    branch: optString(json, 'branch'),
    head: optString(json, 'head'),
    upstream: optString(json, 'upstream'),
    ahead: optInt(json, 'ahead') ?? 0,
    behind: optInt(json, 'behind') ?? 0,
    detached: optBool(json, 'detached') ?? false,
    truncated: optBool(json, 'truncated') ?? false,
  );

  final String root;
  final List<GitFileChange> files;
  final String? branch;
  final String? head;
  final String? upstream;
  final int ahead;
  final int behind;
  final bool detached;
  final bool truncated;

  bool get clean => files.isEmpty;
}

/// A session that was open in the repository when a commit was made.
class GitCommitSession {
  const GitCommitSession({required this.sessionId, required this.agent});

  final String sessionId;
  final String agent;
}

class GitCommit {
  const GitCommit({
    required this.hash,
    required this.shortHash,
    required this.subject,
    this.author = '',
    this.committedAt,
    this.parents = const [],
    this.files = 0,
    this.additions = 0,
    this.deletions = 0,
    this.sessions = const [],
  });

  factory GitCommit.fromJson(Json json) => GitCommit(
    hash: reqString(json, 'hash'),
    shortHash: optString(json, 'shortHash') ?? reqString(json, 'hash').substring(0, 7),
    subject: optString(json, 'subject') ?? '',
    author: optString(json, 'author') ?? '',
    committedAt: optTime(json, 'committedAt'),
    parents: [for (final parent in optList(json, 'parents')) if (parent is String) parent],
    files: optInt(json, 'files') ?? 0,
    additions: optInt(json, 'additions') ?? 0,
    deletions: optInt(json, 'deletions') ?? 0,
    sessions: [
      for (final session in optList(json, 'sessions'))
        if (session is Json && session['sessionId'] is String)
          GitCommitSession(sessionId: session['sessionId']! as String, agent: optString(session, 'agent') ?? ''),
    ],
  );

  final String hash;
  final String shortHash;
  final String subject;
  final String author;
  final DateTime? committedAt;
  final List<String> parents;
  final int files;
  final int additions;
  final int deletions;

  /// Sessions open in this repository when the commit was made.
  final List<GitCommitSession> sessions;

  bool get isMerge => parents.length > 1;
}

class GitLogPage {
  const GitLogPage({required this.commits, required this.hasMore});

  factory GitLogPage.fromJson(Json json) => GitLogPage(
    commits: [for (final commit in optList(json, 'commits')) GitCommit.fromJson(asJson(commit, 'commit'))],
    hasMore: optBool(json, 'hasMore') ?? false,
  );

  final List<GitCommit> commits;
  final bool hasMore;
}

class GitDiffFile {
  const GitDiffFile({
    required this.path,
    required this.status,
    this.oldPath,
    this.additions = 0,
    this.deletions = 0,
    this.binary = false,
    this.patch,
    this.truncated = false,
    this.blocked,
  });

  factory GitDiffFile.fromJson(Json json) => GitDiffFile(
    path: reqString(json, 'path'),
    status: optString(json, 'status') ?? 'modified',
    oldPath: optString(json, 'oldPath'),
    additions: optInt(json, 'additions') ?? 0,
    deletions: optInt(json, 'deletions') ?? 0,
    binary: optBool(json, 'binary') ?? false,
    patch: optString(json, 'patch'),
    truncated: optBool(json, 'truncated') ?? false,
    blocked: optString(json, 'blocked'),
  );

  final String path;

  /// modified, added, deleted, renamed, untracked.
  final String status;
  final String? oldPath;
  final int additions;
  final int deletions;
  final bool binary;

  /// Hunk text from the first `@@`; null when the bridge left it out (too large).
  final String? patch;
  final bool truncated;

  /// Why the bridge withheld the content (`secret_file`), or null.
  final String? blocked;
}

class GitDiff {
  const GitDiff({required this.files, this.commit, this.truncated = false});

  factory GitDiff.fromJson(Json json) {
    final commit = optJson(json, 'commit');
    return GitDiff(
      files: [for (final file in optList(json, 'files')) GitDiffFile.fromJson(asJson(file, 'file'))],
      commit: commit == null ? null : GitCommit.fromJson(commit),
      truncated: optBool(json, 'truncated') ?? false,
    );
  }

  final List<GitDiffFile> files;
  final GitCommit? commit;
  final bool truncated;
}

/// One line of a unified diff hunk, with its line numbers.
enum DiffLineKind { hunk, context, added, removed, note }

class DiffLine {
  const DiffLine(this.kind, this.text, {this.oldLine, this.newLine});

  final DiffLineKind kind;

  /// The line without its leading marker (`+`, `-`, space).
  final String text;
  final int? oldLine;
  final int? newLine;
}

final _hunkHeader = RegExp(r'^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@');

/// Splits hunk text into lines and numbers them from the `@@ -a,b +c,d @@` headers.
List<DiffLine> parseDiffLines(String patch) {
  final lines = <DiffLine>[];
  var oldLine = 0;
  var newLine = 0;
  for (final raw in patch.split('\n')) {
    final header = _hunkHeader.firstMatch(raw);
    if (header != null) {
      oldLine = int.parse(header.group(1)!);
      newLine = int.parse(header.group(2)!);
      lines.add(DiffLine(DiffLineKind.hunk, raw));
    } else if (raw.startsWith('+')) {
      lines.add(DiffLine(DiffLineKind.added, raw.substring(1), newLine: newLine++));
    } else if (raw.startsWith('-')) {
      lines.add(DiffLine(DiffLineKind.removed, raw.substring(1), oldLine: oldLine++));
    } else if (raw.startsWith(r'\')) {
      lines.add(DiffLine(DiffLineKind.note, raw)); // "\ No newline at end of file"
    } else {
      lines.add(DiffLine(DiffLineKind.context, raw.isEmpty ? '' : raw.substring(1),
          oldLine: oldLine++, newLine: newLine++));
    }
  }
  return lines;
}
