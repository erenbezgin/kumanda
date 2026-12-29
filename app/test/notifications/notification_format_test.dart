import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/notifications/notification_format.dart';
import 'package:kumanda/protocol/models.dart';

PermissionRequest _approval({
  String toolName = 'Write',
  String title = 'Write',
  ToolKind kind = ToolKind.edit,
  Map<String, Object?> rawInput = const {},
  List<String> locations = const [],
  List<FileDiff> diffs = const [],
  String? description,
}) => PermissionRequest(
  rpcId: 'perm_1',
  sessionId: 'sess_1',
  permissionId: 'perm_1',
  toolCall: ToolCall(
    toolCallId: 'tc_1',
    title: title,
    kind: kind,
    status: ToolCallStatus.pending,
    rawInput: rawInput,
    locations: locations,
    toolName: toolName,
    diffs: diffs,
  ),
  description: description,
);

void main() {
  test('notificationTitle combines agent title and project folder name', () {
    expect(notificationTitle('Claude Code', r'C:\Users\Eren\projeler\kumanda\'), 'Claude Code · kumanda');
    expect(notificationTitle('Codex', '/home/user/my-app'), 'Codex · my-app');
  });

  test('file edit approvals show only tool and filename, never file contents', () {
    final req = _approval(
      toolName: 'Write',
      rawInput: {
        'file_path': r'C:\proj\lib\main.dart',
        'content': 'const secretApiKey = "super-secret-value";',
      },
      diffs: [
        const FileDiff(
          path: r'C:\proj\lib\main.dart',
          oldText: 'old secret line',
          newText: 'new secret line',
        ),
      ],
    );

    final formatted = formatApprovalNotification(req, agentTitle: 'Claude Code', cwd: r'C:\proj');
    expect(formatted.title, 'Claude Code · proj');
    expect(formatted.body, 'Write · main.dart');
    expect(formatted.body, isNot(contains('super-secret-value')));
    expect(formatted.body, isNot(contains('new secret line')));
  });

  test('secret files (.env, .pem, .ssh) are replaced with a generic label', () {
    for (final secretPath in [
      r'C:\proj\.env',
      r'C:\proj\.env.production',
      r'C:\proj\certs\server.pem',
      r'C:\Users\Eren\.ssh\id_ed25519',
      r'C:\proj\.data\token',
    ]) {
      final req = _approval(
        toolName: 'Edit',
        rawInput: {'file_path': secretPath, 'new_string': 'DB_PASS=hunter2'},
      );
      final formatted = formatApprovalNotification(req, agentTitle: 'Gemini', cwd: r'C:\proj');
      expect(formatted.body, 'Edit · ${S.notifSecretFile}', reason: secretPath);
      expect(formatted.body, isNot(contains('hunter2')));
      expect(formatted.body, isNot(contains('.env')));
    }
  });

  test('commands redact env vars, CLI flags, bearer headers, known keys, URL creds and opaque tokens', () {
    final cases = [
      ('API_KEY=my-secret-123 npm test', 'Bash: API_KEY=${S.notifRedacted} npm test'),
      ('TOKEN=my-short-tok python run.py', 'Bash: TOKEN=${S.notifRedacted} python run.py'),
      ('gh auth login --token my-secret-tok', 'Bash: gh auth login --token ${S.notifRedacted}'),
      ('cli --api-key "super-secret-val" run', 'Bash: cli --api-key ${S.notifRedacted} run'),
      ('curl -H "Authorization: Bearer abc123def456" https://x.dev', 'Bash: curl -H "Authorization: Bearer ${S.notifRedacted}" https://x.dev'),
      ('curl -H "Authorization: Basic dXNlcjpwYXNz" https://x.dev', 'Bash: curl -H "Authorization: Basic ${S.notifRedacted}" https://x.dev'),
      ('echo sk-ant-api03-abcdef1234567890xyz', 'Bash: echo ${S.notifRedacted}'),
      ('echo AIzaSyA1234567890abcdefghijklmno', 'Bash: echo ${S.notifRedacted}'),
      ('curl https://user:pass123@example.com/api?token=secret99', 'Bash: curl https://${S.notifRedacted}@example.com/api?token=${S.notifRedacted}'),
      ('psql postgres://admin:s3cr3t@db.local/app', 'Bash: psql postgres://${S.notifRedacted}@db.local/app'),
      ('open https://pc.ts.net/#token=testtoken0123456789abcdefghijklmnop', 'Bash: open https://pc.ts.net/#token=${S.notifRedacted}'),
      ('cat .env && ls', 'Bash: cat ${S.notifSecretFile} && ls'),
      ('cmd --auth a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6q7r8', 'Bash: cmd --auth ${S.notifRedacted}'),
    ];

    for (final (cmd, expected) in cases) {
      final req = _approval(
        toolName: 'Bash',
        kind: ToolKind.execute,
        rawInput: {'command': cmd},
      );
      final formatted = formatApprovalNotification(req, agentTitle: 'Claude Code', cwd: r'C:\proj');
      expect(formatted.body, expected, reason: cmd);
    }
  });

  test('long commands are collapsed onto one line and truncated cleanly', () {
    final longCmd = 'python -m pytest\n  ${List.filled(40, 'tests/test_item.py').join(' ')}';
    final req = _approval(
      toolName: 'run_command',
      kind: ToolKind.execute,
      rawInput: {'CommandLine': longCmd},
    );
    final formatted = formatApprovalNotification(req, agentTitle: 'Antigravity', cwd: r'C:\proj');
    expect(formatted.body.length, lessThanOrEqualTo(maxNotificationBodyLength));
    expect(formatted.body, endsWith('…'));
    expect(formatted.body, isNot(contains('\n')));
  });

  test('turn completed, turn error and agent error formatting', () {
    final completed = formatTurnNotification(
      const TurnEnded(status: TurnStatus.completed, isError: false, durationMs: 65000),
      agentTitle: 'Codex',
      cwd: r'C:\proj\kumanda',
    );
    expect(completed.title, 'Codex · kumanda');
    expect(completed.body, '${S.notifTurnCompleted} · 1 dk 5 sn');

    final failed = formatTurnNotification(
      const TurnEnded(status: TurnStatus.error, isError: true, errorMessage: 'API_KEY=secret42 invalid'),
      agentTitle: 'Codex',
      cwd: r'C:\proj\kumanda',
    );
    expect(failed.body, '${S.notifTurnFailed}: API_KEY=${S.notifRedacted} invalid');

    final agentErr = formatAgentErrorNotification(
      const AgentError('Bearer topsecret123 failed'),
      agentTitle: 'Claude Code',
      cwd: r'C:\proj\kumanda',
    );
    expect(agentErr.body, '${S.notifAgentError}: Bearer ${S.notifRedacted} failed');
  });

  test('verification notification formatting never includes output or command text', () {
    final failed = formatVerificationNotification(
      const VerificationUpdate(
        state: VerificationState.failed,
        command: 'pytest --token super-secret-cmd',
        exitCode: 3,
        durationMs: 5000,
        tail: 'SECRET_VALUE=top-secret-output\nFAIL',
      ),
      agentTitle: 'Claude Code',
      cwd: r'C:\proj\kumanda',
    );
    expect(failed.title, 'Claude Code · kumanda');
    expect(failed.body, S.verificationFailed(3));
    expect(failed.body, isNot(contains('top-secret-output')));
    expect(failed.body, isNot(contains('super-secret-cmd')));

    final timeout = formatVerificationNotification(
      const VerificationUpdate(state: VerificationState.timeout, tail: 'secret output'),
      agentTitle: 'Codex',
      cwd: r'C:\proj\kumanda',
    );
    expect(timeout.body, S.verificationTimeout);
    expect(timeout.body, isNot(contains('secret output')));

    final error = formatVerificationNotification(
      const VerificationUpdate(state: VerificationState.error, tail: 'secret stack'),
      agentTitle: 'Gemini',
      cwd: r'C:\proj\kumanda',
    );
    expect(error.body, S.verificationError);
    expect(error.body, isNot(contains('secret stack')));

    final unknown = formatVerificationNotification(
      const VerificationUpdate(state: VerificationState.unknown, tail: 'secret'),
      agentTitle: 'Gemini',
      cwd: r'C:\proj\kumanda',
    );
    expect(unknown.body, S.verificationUnknown);
    expect(unknown.body, isNot(contains('secret')));
  });
}
