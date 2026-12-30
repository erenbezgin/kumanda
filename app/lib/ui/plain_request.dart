/// What an approval asks for, in words anyone understands, and one line on
/// what that means. Only wording: whether it may be approved quickly is
/// decided by `isQuickApproveAllowed`, never here.
library;

import '../l10n/strings.dart';
import '../protocol/models.dart';
import 'format.dart';

typedef PlainRequest = ({String title, String help});

final _several = RegExp(r'&&|\|\||[;|\n]');
final _delete = RegExp(
  r'(?:^|[\s;&|({"])(?:rm|del|erase|rd|rmdir|ri|remove-item|unlink|shutil\.rmtree)(?:$|\s)|\s-delete\b|\bgit\s+clean\b|rmtree',
  caseSensitive: false,
);
final _push = RegExp(r'\bgit\b[^\n;|&]*\bpush\b|\bpublish\b', caseSensitive: false);
final _commit = RegExp(r'\bgit\b[^\n;|&]*\bcommit\b', caseSensitive: false);
final _install = RegExp(
  r'\b(?:npm|pnpm|yarn|bun)\s+(?:i|install|add|ci)\b|\b(?:pip3?|uv|poetry|cargo|gem|go|dotnet|composer|apt(?:-get)?|brew|winget|choco|scoop)'
  r'\s+(?:pip\s+)?(?:install|add|get)\b|\bflutter\s+pub\s+(?:add|get)\b',
  caseSensitive: false,
);
final _tests = RegExp(
  r'\bpytest\b|\bunittest\b|\b(?:npm|pnpm|yarn|bun|flutter|dart|cargo|go|dotnet|mvn|gradlew?)\b[^\n;|&]*\btest\b|\bjest\b|\bvitest\b',
  caseSensitive: false,
);
final _build = RegExp(
  r'\b(?:npm|pnpm|yarn|bun)\s+run\s+build\b|\b(?:flutter|cargo|go|dotnet|gradlew?|docker)\s+build\b|\bmake\b|\bmsbuild\b|\btsc\b',
  caseSensitive: false,
);

String _file(ToolCall call) {
  final input = call.rawInput;
  final path = input['file_path'] ?? input['notebook_path'] ?? input['path'] ?? input['absolute_path'];
  if (path is String && path.isNotEmpty) return folderName(path);
  final known = [...call.locations, for (final diff in call.diffs) diff.path].map(folderName).toSet();
  return known.length == 1 ? known.single : '';
}

PlainRequest plainRequest(ToolCall call) {
  switch (call.kind) {
    case ToolKind.execute:
      return _command(toolCommand(call) ?? call.title);
    case ToolKind.edit:
      return (title: S.wantsEdit(_file(call)), help: S.wantsEditHelp);
    case ToolKind.read || ToolKind.search:
      return (title: S.wantsRead(_file(call)), help: S.wantsReadHelp);
    case ToolKind.fetch:
      return (title: S.wantsWeb, help: S.wantsWebHelp);
    case ToolKind.think || ToolKind.switchMode || ToolKind.other:
      return (title: S.wantsOther(call.name), help: S.wantsOtherHelp);
  }
}

PlainRequest _command(String command) {
  // The most serious part names the whole command, so nothing hides behind a harmless one.
  if (_delete.hasMatch(command)) return (title: S.wantsDelete, help: S.wantsDeleteHelp);
  if (_push.hasMatch(command)) return (title: S.wantsPush, help: S.wantsPushHelp);
  if (_several.hasMatch(command.trim())) return (title: S.wantsSeveral, help: S.wantsSeveralHelp);
  if (_install.hasMatch(command)) return (title: S.wantsInstall, help: S.wantsInstallHelp);
  if (_commit.hasMatch(command)) return (title: S.wantsCommit, help: S.wantsCommitHelp);
  if (_tests.hasMatch(command)) return (title: S.wantsTests, help: S.wantsTestsHelp);
  if (_build.hasMatch(command)) return (title: S.wantsBuild, help: S.wantsBuildHelp);
  return (title: S.wantsCommand, help: S.wantsCommandHelp);
}
