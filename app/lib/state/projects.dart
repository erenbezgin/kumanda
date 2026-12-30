/// The folders the user works in: the allowed ones plus those of past sessions.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../protocol/models.dart';
import '../ui/format.dart';
import 'bridge_store.dart';
import 'providers.dart';

class Project {
  const Project({required this.path, required this.name, this.sessions = const []});

  final String path;
  final String name;

  /// Newest first.
  final List<SessionInfo> sessions;

  int get open => sessions.where((s) => s.isOpen).length;
  DateTime? get lastUsed => sessions.firstOrNull?.lastTurn?.endedAt ?? sessions.firstOrNull?.createdAt;
}

/// The same folder written differently (`C:\a`, `c:/a/`) is one project.
/// So is a separate copy kumanda made inside it (`<project>/.kumanda/<name>`).
String folderKey(String path) => _slashed(projectFolder(path)).toLowerCase();

String _slashed(String path) => path.replaceAll(r'\', '/').replaceAll(RegExp(r'/+$'), '');

final _copy = RegExp(r'[\\/]\.kumanda[\\/][^\\/]+[\\/]*$');

/// Whether [path] is a separate working copy kumanda made for an agent.
bool isSeparateCopy(String path) => _copy.hasMatch(path);

/// The project a separate copy belongs to; any other path as it is.
String projectFolder(String path) => path.replaceFirst(_copy, '');

List<Project> projectsOf(List<FolderEntry> roots, List<SessionInfo> sessions) {
  final paths = <String, String>{for (final root in roots) folderKey(root.path): root.path};
  final byFolder = <String, List<SessionInfo>>{};
  for (final session in sessions) {
    final key = folderKey(session.cwd);
    if (key.isEmpty) continue;
    paths.putIfAbsent(key, () => projectFolder(session.cwd));
    byFolder.putIfAbsent(key, () => []).add(session);
  }
  final projects = [
    for (final MapEntry(:key, value: path) in paths.entries)
      Project(path: path, name: folderName(path), sessions: byFolder[key] ?? const []),
  ];
  final epoch = DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);
  return projects..sort((a, b) => (b.lastUsed ?? epoch).compareTo(a.lastUsed ?? epoch));
}

/// The bridge's allowed folders; asked again whenever the connection comes back.
final allowedRootsProvider = FutureProvider.autoDispose<List<FolderEntry>>((ref) async {
  if (!ref.watch(bridgeStatusProvider.select((s) => s.isConnected))) return const [];
  return (await ref.read(bridgeStoreProvider.notifier).listFolders()).folders;
});
