import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/timeline.dart';
import 'package:kumanda/ui/plain_request.dart';
import 'package:kumanda/ui/widgets/timeline_tiles.dart';

ToolCall _call(ToolKind kind, [Map<String, Object?> input = const {}, String id = 't', List<String> at = const []]) =>
    ToolCall(
      toolCallId: id,
      title: 'x',
      kind: kind,
      status: ToolCallStatus.completed,
      rawInput: input,
      toolName: 'Tool',
      locations: at,
    );

void main() {
  test('commands are named by what they do, the most serious part first', () {
    final expected = {
      'npm install express': S.wantsInstall,
      'pip install -r requirements.txt': S.wantsInstall,
      'python -m pytest -q': S.wantsTests,
      'flutter test': S.wantsTests,
      'git commit -m "x"': S.wantsCommit,
      'git -C repo push origin main': S.wantsPush,
      'npm test && git push': S.wantsPush,
      'npm test; rm -rf build': S.wantsDelete,
      'Remove-Item -Recurse x': S.wantsDelete,
      'git clean -fdx': S.wantsDelete,
      'cd app && npm install': S.wantsSeveral,
      'flutter build apk': S.wantsBuild,
      'node server.js': S.wantsCommand,
    };
    for (final MapEntry(key: command, value: title) in expected.entries) {
      expect(plainRequest(_call(ToolKind.execute, {'command': command})).title, title, reason: command);
    }
  });

  test('files are named without their folders', () {
    expect(plainRequest(_call(ToolKind.edit, {'file_path': r'C:\a\b\app.dart'})).title, S.wantsEdit('app.dart'));
    expect(plainRequest(_call(ToolKind.edit)).title, S.wantsEdit(''));
    expect(plainRequest(_call(ToolKind.other)).title, S.wantsOther('Tool'));
  });

  test("an agent's steps fold into one row and only the newest finish counts files", () {
    final ts = DateTime(2026);
    var seq = 0;
    MessageItem say(MessageRole role) => MessageItem(++seq, ts, role: role, text: 'x');
    ToolCallItem edit(String path) =>
        ToolCallItem(++seq, ts, call: _call(ToolKind.edit, const {}, 't$seq', [path]), status: ToolCallStatus.completed);
    TurnEndItem end() => TurnEndItem(++seq, ts, const TurnEnded(status: TurnStatus.completed, isError: false));
    final rows = timelineRows([
      say(MessageRole.user),
      edit(r'C:\a.dart'),
      say(MessageRole.agent),
      end(),
      say(MessageRole.user),
      say(MessageRole.thought),
      edit(r'C:\a.dart'),
      edit('c:/A.dart'),
      edit(r'C:\b.dart'),
      say(MessageRole.agent),
      end(),
    ]);
    expect(rows.whereType<StepsRow>().single.steps, hasLength(4));
    expect([for (final row in rows.whereType<ItemRow>()) if (row.item is TurnEndItem) row.changedFiles], [null, 2]);
  });
}
