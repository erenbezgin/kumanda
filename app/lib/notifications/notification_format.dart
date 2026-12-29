/// Formatting and secret redaction for notification titles and bodies.
///
/// Pure Dart: no Flutter imports, so tests stay fast and isolated.
library;

import '../l10n/strings.dart';
import '../protocol/models.dart';

const maxNotificationBodyLength = 120;

/// Last component of a Windows or POSIX path: `C:\projeler\app` -> `app`.
String folderBaseName(String path) {
  final trimmed = path.replaceAll(RegExp(r'[\\/]+$'), '');
  if (trimmed.isEmpty) return path;
  final sep = trimmed.lastIndexOf(RegExp(r'[\\/]'));
  final name = sep == -1 ? trimmed : trimmed.substring(sep + 1);
  return name.isEmpty ? path : name;
}

String notificationTitle(String agentTitle, String cwd) {
  final folder = folderBaseName(cwd.trim());
  if (folder.isEmpty) return agentTitle;
  return '$agentTitle · $folder';
}

final _secretDirs = <String>{'.ssh', '.aws', '.gnupg', '.azure', '.kube', '.docker', '.data'};

final _secretNamePatterns = <RegExp>[
  RegExp(r'^\.env(?:\..*)?$'),
  RegExp(r'^\.envrc$'),
  RegExp(r'^.*\.pem$'),
  RegExp(r'^.*\.key$'),
  RegExp(r'^.*\.p12$'),
  RegExp(r'^.*\.pfx$'),
  RegExp(r'^.*\.jks$'),
  RegExp(r'^.*\.keystore$'),
  RegExp(r'^.*\.kdbx$'),
  RegExp(r'^id_(?:rsa|dsa|ecdsa|ed25519).*$'),
  RegExp(r'^.*\.ppk$'),
  RegExp(r'^credentials(?:\..*)?$'),
  RegExp(r'^.*credentials.*\.json$'),
  RegExp(r'^\.git-credentials$'),
  RegExp(r'^\.netrc$'),
  RegExp(r'^_netrc$'),
  RegExp(r'^\.npmrc$'),
  RegExp(r'^\.pypirc$'),
  RegExp(r'^\.pgpass$'),
  RegExp(r'^secrets?\..*$'),
  RegExp(r'^.*\.secrets?$'),
  RegExp(r'^(?:.*\.)?token$'),
  RegExp(r'^known_hosts$'),
  RegExp(r'^authorized_keys$'),
  RegExp(r'^service-account.*\.json$'),
  RegExp(r'^kumanda\.db$'),
];

bool isSecretPath(String path) {
  final parts = path
      .split(RegExp(r'[\\/]+'))
      .map((p) => p.replaceAll(RegExp(r'[. ]+$'), '').toLowerCase())
      .where((p) => p.isNotEmpty)
      .toList();
  if (parts.isEmpty) return false;
  for (final part in parts) {
    if (_secretDirs.contains(part)) return true;
  }
  final name = parts.last;
  return _secretNamePatterns.any((re) => re.hasMatch(name));
}

// Redaction patterns applied in order after whitespace normalization.
final _urlCredentialsRe = RegExp(r'([a-zA-Z][a-zA-Z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@');
final _urlFragmentOrQuerySecretRe = RegExp(
  r'([#?&](?:token|key|api[_-]?key|secret|password|passwd|auth|access_token)=)[^&\s]+',
  caseSensitive: false,
);
final _bearerRe = RegExp(r'\b(Bearer|Basic)\s+([^\s"\x27]+)', caseSensitive: false);
final _keyValueSecretRe = RegExp(
  r'\b([A-Za-z0-9_.-]*(?:token|secret|password|passwd|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential|cookie|session[_-]?id|auth(?:orization)?)[A-Za-z0-9_.-]*)\s*([=:])\s*(?!(?:Bearer|Basic)\b)(?:"[^"]*"|'
  "'"
  r"[^']*'|[^\s;"
  '"'
  r"']+)",
  caseSensitive: false,
);
final _cliFlagSecretRe = RegExp(
  r'(--(?:token|api[-_]?key|secret|password|passwd|auth|bearer|access[-_]?token))\s+(?:"[^"]*"|'
  "'"
  r"[^']*'|[^\s;"
  '"'
  r"']+)",
  caseSensitive: false,
);
final _knownPrefixSecretRe = RegExp(
  r'\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pou]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|AIza[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]+|tskey-[A-Za-z0-9-]+|npm_[A-Za-z0-9]{16,})\b',
);
final _opaqueLongTokenRe = RegExp(r'(?<![A-Za-z0-9_\\/-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_\\/-])');
final _hasLetter = RegExp(r'[A-Za-z]');
final _hasDigit = RegExp(r'[0-9]');

String sanitizeNotificationText(String raw, {int maxLength = maxNotificationBodyLength}) {
  var text = raw.replaceAll(RegExp(r'[\r\n\t]+'), ' ').replaceAll(RegExp(r' {2,}'), ' ').trim();
  if (text.isEmpty) return '';

  text = text.replaceAllMapped(_urlCredentialsRe, (m) => '${m.group(1)}${S.notifRedacted}@');
  text = text.replaceAllMapped(_urlFragmentOrQuerySecretRe, (m) => '${m.group(1)}${S.notifRedacted}');
  text = text.replaceAllMapped(_bearerRe, (m) => '${m.group(1)} ${S.notifRedacted}');
  text = text.replaceAllMapped(_keyValueSecretRe, (m) => '${m.group(1)}${m.group(2)}${S.notifRedacted}');
  text = text.replaceAllMapped(_cliFlagSecretRe, (m) => '${m.group(1)} ${S.notifRedacted}');
  text = text.replaceAll(_knownPrefixSecretRe, S.notifRedacted);
  text = text.replaceAllMapped(_opaqueLongTokenRe, (m) {
    final token = m.group(0)!;
    return _hasLetter.hasMatch(token) && _hasDigit.hasMatch(token) ? S.notifRedacted : token;
  });

  if (text.length <= maxLength) return text;
  if (maxLength <= 1) return '…';
  return '${text.substring(0, maxLength - 1).trimRight()}…';
}

const _pathKeys = <String>[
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
];

String? _extractCommand(ToolCall call) {
  final raw = call.rawInput;
  for (final key in const ['command', 'CommandLine', 'commandLine', 'cmd', 'script']) {
    final value = raw[key];
    if (value is String && value.trim().isNotEmpty) return value;
    if (value is List && value.isNotEmpty) return value.join(' ');
  }
  return null;
}

List<String> _extractPaths(ToolCall call) {
  final found = <String>[...call.locations, for (final diff in call.diffs) diff.path];
  final raw = call.rawInput;
  for (final key in _pathKeys) {
    final value = raw[key];
    if (value is String && value.isNotEmpty) found.add(value);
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
  final seen = <String>{};
  final unique = <String>[];
  for (final path in found) {
    final trimmed = path.trim();
    if (trimmed.isEmpty) continue;
    final key = trimmed.replaceAll('/', r'\').toLowerCase();
    if (seen.add(key)) unique.add(trimmed);
  }
  return unique;
}

String _redactCommandSecretPaths(String command) {
  // Replace tokens referencing secret files like .env, id_rsa, *.pem inside commands.
  return command.replaceAllMapped(RegExp(r'[^\s|;&<>()"]+'), (m) {
    final token = m.group(0)!;
    final stripped = token.replaceAll(RegExp("^['\"]|['\"]\$"), '');
    return isSecretPath(stripped) ? S.notifSecretFile : token;
  });
}

({String title, String body}) formatApprovalNotification(
  PermissionRequest request, {
  required String agentTitle,
  required String cwd,
}) {
  final title = notificationTitle(agentTitle, cwd);
  final call = request.toolCall;
  final tool = request.toolLabel;

  final command = _extractCommand(call);
  if (command != null) {
    final safeCommand = _redactCommandSecretPaths(command);
    final body = sanitizeNotificationText('$tool: $safeCommand');
    return (title: title, body: body.isEmpty ? tool : body);
  }

  final paths = _extractPaths(call);
  if (paths.isNotEmpty) {
    if (paths.any(isSecretPath)) {
      return (title: title, body: '$tool · ${S.notifSecretFile}');
    }
    final primary = folderBaseName(paths.first);
    final suffix = paths.length > 1 ? ' (+${paths.length - 1})' : '';
    final body = sanitizeNotificationText('$tool · $primary$suffix');
    return (title: title, body: body.isEmpty ? tool : body);
  }

  final fallback = request.description ?? (call.title.isNotEmpty ? call.title : tool);
  final body = sanitizeNotificationText(fallback);
  return (title: title, body: body.isEmpty ? tool : body);
}

({String title, String body}) formatTurnNotification(
  TurnEnded end, {
  required String agentTitle,
  required String cwd,
}) {
  final title = notificationTitle(agentTitle, cwd);
  if (end.status == TurnStatus.error) {
    final msg = end.errorMessage?.trim();
    final raw = msg != null && msg.isNotEmpty ? '${S.notifTurnFailed}: $msg' : S.notifTurnFailed;
    return (title: title, body: sanitizeNotificationText(raw));
  }
  if (end.durationMs != null) {
    final seconds = (end.durationMs! / 1000).round();
    final duration = seconds < 60 ? S.seconds(seconds) : S.minutesSeconds(seconds ~/ 60, seconds % 60);
    return (title: title, body: '${S.notifTurnCompleted} · $duration');
  }
  return (title: title, body: S.notifTurnCompleted);
}

({String title, String body}) formatAgentErrorNotification(
  AgentError error, {
  required String agentTitle,
  required String cwd,
}) {
  final title = notificationTitle(agentTitle, cwd);
  return (title: title, body: sanitizeNotificationText('${S.notifAgentError}: ${error.message}'));
}

/// Formats a failed, timed-out or errored verification check notification.
///
/// Output text (`tail`) and command text are intentionally never included.
({String title, String body}) formatVerificationNotification(
  VerificationUpdate update, {
  required String agentTitle,
  required String cwd,
}) {
  final title = notificationTitle(agentTitle, cwd);
  final raw = switch (update.state) {
    VerificationState.failed => S.notifVerificationFailed(update.exitCode),
    VerificationState.timeout => S.notifVerificationTimeout,
    VerificationState.error => S.notifVerificationError,
    _ => S.verificationUnknown,
  };
  return (title: title, body: sanitizeNotificationText(raw));
}
