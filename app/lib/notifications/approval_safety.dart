/// Fail-closed safety check deciding whether an approval notification may
/// show a one-tap "Onayla" button.
///
/// Mirrors the bridge's never-auto rules (bridge/kumanda_bridge/rules.py).
/// Anything dangerous, suspicious or unknown returns `false`, leaving only
/// "Uygulamada incele" so the user inspects the full details in the app.
///
/// Pure Dart: no Flutter or `dart:io` filesystem calls.
library;

import '../protocol/models.dart';
import 'notification_format.dart';

const _allPathKeys = <String>[
  'file_path',
  'notebook_path',
  'path',
  'Path',
  'absolute_path',
  'filePath',
  'TargetFile',
  'target_file',
  'AbsolutePath',
  'dir_path',
  'directory',
  'DirectoryPath',
  'SearchPath',
  'cwd',
  'Cwd',
];

const _commandKeys = <String>['command', 'CommandLine', 'commandLine', 'cmd', 'script'];

String _windowsName(String part) => part.replaceAll(RegExp(r'[. ]+$'), '').toLowerCase();

bool _hasGitSegment(String path) =>
    path.split(RegExp(r'[\\/]+')).where((p) => p.isNotEmpty).any((p) => _windowsName(p) == '.git');

class _NormPath {
  const _NormPath(this.root, this.segments);
  final String root; // lowercased drive "c:" or "/"
  final List<String> segments;
}

_NormPath? _normalizeRaw(String raw) {
  var text = raw.trim();
  if ((text.startsWith('"') && text.endsWith('"')) || (text.startsWith("'") && text.endsWith("'"))) {
    if (text.length >= 2) text = text.substring(1, text.length - 1).trim();
  }
  if (text.isEmpty || text.contains('\x00')) return null;
  if (text.startsWith('file:///')) text = text.substring('file:///'.length);
  if (RegExp(r'^/[A-Za-z]:[\\/]').hasMatch(text)) text = text.substring(1);
  if (text.startsWith(r'\\') || text.startsWith('//')) return null;
  final hasDrivePrefix = RegExp(r'^[A-Za-z]:').hasMatch(text);
  if (text.length > 2 && text.substring(2).contains(':')) return null;
  if (!hasDrivePrefix && text.substring(0, text.length < 2 ? text.length : 2).contains(':')) return null;
  if (RegExp(r'^[A-Za-z]:(?![\\/])').hasMatch(text)) return null;
  if (RegExp(r'%\w+%|\$env:|\$\{?\w+', caseSensitive: false).hasMatch(text) || text.startsWith('~')) {
    return null;
  }

  String root;
  String rest;
  if (hasDrivePrefix) {
    root = text.substring(0, 2).toLowerCase();
    rest = text.substring(2);
  } else if (text.startsWith('/')) {
    root = '/';
    rest = text.substring(1);
  } else {
    root = '';
    rest = text;
  }

  final rawParts = rest.split(RegExp(r'[\\/]+')).where((p) => p.isNotEmpty);
  final segments = <String>[];
  for (final part in rawParts) {
    if (part == '.') continue;
    if (part == '..') {
      if (segments.isEmpty || segments.last == '..') {
        if (root.isNotEmpty) return null; // escaping root
        segments.add('..');
      } else {
        segments.removeLast();
      }
      continue;
    }
    segments.add(part);
  }
  return _NormPath(root, segments);
}

bool _isSafeTarget(String raw, String cwd) {
  final base = _normalizeRaw(cwd);
  if (base == null || base.root.isEmpty) return false;
  final target = _normalizeRaw(raw);
  if (target == null) return false;

  final List<String> resolvedSegments;
  if (target.root.isEmpty) {
    final combined = [...base.segments];
    for (final part in target.segments) {
      if (part == '..') {
        if (combined.isEmpty) return false;
        combined.removeLast();
      } else {
        combined.add(part);
      }
    }
    resolvedSegments = combined;
  } else {
    if (target.root != base.root) return false;
    resolvedSegments = target.segments;
  }

  if (resolvedSegments.length < base.segments.length) return false;
  for (var i = 0; i < base.segments.length; i++) {
    if (resolvedSegments[i].toLowerCase() != base.segments[i].toLowerCase()) return false;
  }

  final relSegments = resolvedSegments.sublist(base.segments.length);
  final relPath = relSegments.join('/');
  if (isSecretPath(raw) || (relPath.isNotEmpty && isSecretPath(relPath))) return false;
  if (_hasGitSegment(raw) || relSegments.any((s) => _windowsName(s) == '.git')) return false;
  return true;
}

List<String> _collectPaths(ToolCall call) {
  final found = <String>[...call.locations, for (final diff in call.diffs) diff.path];
  final raw = call.rawInput;
  for (final key in _allPathKeys) {
    final value = raw[key];
    if (value is String && value.isNotEmpty) found.add(value);
  }
  for (final key in const ['paths', 'files', 'file_paths']) {
    final values = raw[key];
    if (values is List) {
      for (final v in values) {
        if (v is String && v.isNotEmpty) found.add(v);
      }
    }
  }
  final changes = raw['changes'];
  if (changes is List) {
    for (final entry in changes) {
      if (entry is Map && entry['path'] is String) found.add(entry['path']! as String);
    }
  } else if (changes is Map) {
    for (final key in changes.keys) {
      if (key is String) found.add(key);
    }
  }
  final edits = raw['edits'];
  if (edits is List) {
    for (final entry in edits) {
      if (entry is Map && entry['file_path'] is String) found.add(entry['file_path']! as String);
    }
  }
  return found.where((p) => p.trim().isNotEmpty).toList();
}

String? _extractCommand(ToolCall call) {
  final raw = call.rawInput;
  for (final key in _commandKeys) {
    final value = raw[key];
    if (value is String && value.trim().isNotEmpty) return value;
    if (value is List && value.isNotEmpty) return value.join(' ');
  }
  return null;
}

String _normalizeCommand(String command) {
  var text = command.replaceAll('`', '').replaceAll('^', '');
  text = text.replaceAll(RegExp(r'[\u2010-\u2015\u2212]'), '-');
  text = text.replaceAll('"', ' ').replaceAll("'", ' ');
  return text.replaceAll(RegExp(r'\s+'), ' ').trim().toLowerCase();
}

({List<String> paths, String rest}) _quotedAbsolutePaths(String command) {
  final paths = <String>[];
  final rest = StringBuffer();
  var index = 0;
  while (index < command.length) {
    final ch = command[index];
    if (ch == '"' || ch == "'") {
      final end = command.indexOf(ch, index + 1);
      if (end != -1) {
        final inner = command.substring(index + 1, end);
        if (RegExp(r'^(?:[A-Za-z]:[\\/]|\\\\)').hasMatch(inner)) {
          paths.add(inner);
          rest.write(' ');
          index = end + 1;
          continue;
        }
      }
    }
    rest.write(ch);
    index++;
  }
  return (paths: paths, rest: rest.toString());
}

const _seg = r'[^|;&\n]*';
const _rmAliases = r'(?:remove-item|ri|rm|del|erase|rd|rmdir)';

final _dangerousCommandPatterns = <RegExp>[
  RegExp('\\brm\\b$_seg\\s(?:-[a-z]*r[a-z]*|--recursive)\\b'),
  RegExp('\\b$_rmAliases\\b$_seg\\s-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?\\b'),
  RegExp('\\b(?:del|erase|rd|rmdir)\\b$_seg\\s/s\\b'),
  RegExp('\\b$_rmAliases\\b$_seg[*?]'),
  RegExp('\\|\\s*$_rmAliases\\b|\\bxargs\\s+$_rmAliases\\b'),
  RegExp('\\bfind\\b$_seg\\s-delete\\b|\\brmtree\\b|\\bgit\\s+clean\\b$_seg\\s-[a-z]*f'),
  RegExp(
    '\\bgit\\b$_seg\\bpush\\b$_seg(?:\\s--force\\S*|\\s-[a-z]*f[a-z]*\\b|\\s\\+\\S|\\s--mirror\\b|\\s--delete\\b|\\s-d\\b|\\s:\\S)',
  ),
  RegExp('\\bgit\\b$_seg\\breset\\b$_seg\\s--hard\\b'),
  RegExp(
    r'\bformat(?:\.com)?\s+[a-z]:|\bformat-volume\b|\bdiskpart\b|\bclear-disk\b|\binitialize-disk\b'
    r'|\bremove-partition\b|\bmkfs\b|\bdd\b[^|;&\n]*\bof=|\bbcdedit\b|\bvssadmin\b|\bcipher\b[^|;&\n]*\s/w'
    r'|\bwevtutil\b[^|;&\n]*\scl\b|\bfsutil\b|\bsfc\b|\bdism\b',
  ),
  RegExp(
    r'\breg(?:\.exe)?\s+(?:add|delete|import|load|unload|restore|copy|save|export)\b|\bregedit\b'
    r'|\b(?:hklm|hkcu|hkcr|hku|hkcc)\b|\bhkey_[a-z_]+|\bregistry::'
    r'|\b(?:set|new|remove|rename|clear)-itemproperty\b',
  ),
  RegExp(r'\bshutdown\b|\b(?:restart|stop)-computer\b|\blogoff\b|\bpowrprof\b|\bsuspend-bitlocker\b'),
  RegExp(r'\b(?:powershell|pwsh)(?:\.exe)?\b[^|;&\n]*\s-(?:e|ec|en\w*)\b'),
];

final _downloadRe = RegExp(
  r'\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|start-bitstransfer|bitsadmin'
  r'|certutil)\b|downloadstring|downloadfile|downloaddata|net\.webclient|\bhttps?://',
);
final _executeRe = RegExp(
  r'\b(?:iex|invoke-expression)\b|\|\s*(?:sh|bash|zsh|dash|python\S*|py|node|cmd|powershell|pwsh'
  r'|iex|invoke-expression)\b|&\s*\(\s*\[scriptblock\]|\[scriptblock\]::create',
);
final _alwaysDownloadExecRe = RegExp(
  r'\bcertutil\b[^|;&\n]*-urlcache|\bmshta\b|\bregsvr32\b[^|;&\n]*https?:'
  r'|\bbitsadmin\b[^|;&\n]*/transfer',
);
final _envPathRe = RegExp(
  r'%(?:userprofile|homepath|homedrive|appdata|localappdata|temp|tmp|systemroot|windir|programdata'
  r'|programfiles|public|onedrive)%|\$env:\w+|\$home\b|(?<![\w])~(?=[\\/\s]|$)',
);
final _absoluteInCommandRe = RegExp(r'(?<![\w.:/\\-])(?:[a-z]:[\\/][^\s|;&<>,()]*|\\\\[^\s|;&<>,()]+)');

bool _isSafeCommand(String command, String cwd) {
  final quoted = _quotedAbsolutePaths(command);
  for (final path in quoted.paths) {
    if (!_isSafeTarget(path, cwd)) return false;
  }
  final text = _normalizeCommand(quoted.rest);
  if (text.isEmpty) return false;

  for (final pattern in _dangerousCommandPatterns) {
    if (pattern.hasMatch(text)) return false;
  }
  if (_alwaysDownloadExecRe.hasMatch(text) || (_downloadRe.hasMatch(text) && _executeRe.hasMatch(text))) {
    return false;
  }
  if (_envPathRe.hasMatch(text)) return false;

  for (final match in _absoluteInCommandRe.allMatches(text)) {
    if (!_isSafeTarget(match.group(0)!, cwd)) return false;
  }

  for (final token in text.split(RegExp(r'[\s|;&<>,()=]+'))) {
    if (token.isEmpty) continue;
    if ((token.startsWith(r'\') && !token.startsWith(r'\\')) || RegExp(r'^/[^/\s]+/').hasMatch(token)) {
      return false;
    }
    if (token.split(RegExp(r'[\\/]')).contains('..')) {
      if (!_isSafeTarget(token, cwd)) return false;
    }
    if (isSecretPath(token) || _hasGitSegment(token)) return false;
  }
  return true;
}

/// Returns `true` only when [request] is clearly ordinary and safe for quick
/// notification approval; returns `false` (fail-closed) for anything dangerous,
/// suspicious, outside [cwd], or unknown.
bool isQuickApproveAllowed(PermissionRequest request, {required String cwd}) {
  if (cwd.trim().isEmpty) return false;
  if (request.blockedPath != null && request.blockedPath!.trim().isNotEmpty) return false;
  if (request.autoBlockedReason != null && request.autoBlockedReason!.trim().isNotEmpty) return false;

  final call = request.toolCall;
  if (call.toolName == 'Permissions') return false;

  if (call.kind != ToolKind.edit &&
      call.kind != ToolKind.read &&
      call.kind != ToolKind.search &&
      call.kind != ToolKind.execute) {
    return false;
  }

  final paths = _collectPaths(call);
  for (final path in paths) {
    if (!_isSafeTarget(path, cwd)) return false;
  }

  final command = _extractCommand(call);
  if (command != null) {
    return _isSafeCommand(command, cwd);
  }
  if (call.kind == ToolKind.execute) return false;

  // Non-command tools (edit/read/search) without a known path fail closed.
  return paths.isNotEmpty;
}
