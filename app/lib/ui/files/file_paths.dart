/// Path, entry-name and sorting helpers for the file browser.
library;

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';

/// Joins a child entry [name] onto an absolute Windows [parent] path.
String joinChildPath(String parent, String name) {
  if (parent.endsWith(r'\') || parent.endsWith('/')) return '$parent$name';
  return '$parent\\$name';
}

/// Keeps folders before files while preserving the bridge's order inside each group.
List<FileEntry> foldersFirst(List<FileEntry> entries) => [
  for (final entry in entries)
    if (entry.isFolder) entry,
  for (final entry in entries)
    if (!entry.isFolder) entry,
];

final _invalidNameChars = RegExp(r'[\\/:<>"|?*]');

/// Returns a Turkish validation message, or null when [raw] is a usable leaf name.
///
/// The bridge performs the authoritative check (including reserved device names).
String? validateNewEntryName(String raw) {
  if (raw.isEmpty) return S.fileNameEmpty;
  if (raw.length > 255) return S.fileNameTooLong;
  if (raw == '.' || raw == '..' || raw.endsWith('.') || raw.endsWith(' ')) {
    return S.fileNameDotOrSpace;
  }
  if (_invalidNameChars.hasMatch(raw)) return S.fileNameInvalidChars;
  for (final code in raw.codeUnits) {
    if (code < 0x20 || code == 0x7F) return S.fileNameControlChars;
  }
  return null;
}

/// Converts CRLF and lone CR line endings to LF before sending to `files/write`.
String normalizeToLf(String text) => text.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
