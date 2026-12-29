import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/git_models.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/ui/git/changes_view.dart';
import 'package:kumanda/ui/widgets/diff_view.dart';

import '../support/fake_bridge.dart';

void main() {
  testWidgets('diff lines are numbered and colored by kind', (tester) async {
    await tester.pumpWidget(const MaterialApp(
      home: Scaffold(body: DiffLinesView(patch: '@@ -1,2 +1,2 @@\n bir\n-iki\n+IKI')),
    ));
    expect(find.textContaining('@@ -1,2 +1,2 @@'), findsOneWidget);
    expect(find.textContaining('IKI'), findsOneWidget);
    final added = tester.widget<Container>(find.ancestor(of: find.textContaining('IKI'), matching: find.byType(Container)).first);
    final removed = tester.widget<Container>(find.ancestor(of: find.textContaining('iki'), matching: find.byType(Container)).first);
    expect(added.color, isNot(removed.color));
    expect(added.color, isNot(Colors.transparent));
  });

  testWidgets('a secret file says why it has no content and offers no load button', (tester) async {
    final file = GitDiffFile.fromJson({
      'path': '.env', 'status': 'modified', 'patch': null, 'truncated': true, 'blocked': 'secret_file',
    });
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: DiffPlaceholder(file: file, onLoad: () {}))));
    expect(find.text(S.secretFileHidden), findsOneWidget);
    expect(find.text(S.noTextChanges), findsNothing);
    expect(find.text(S.loadPatch), findsNothing);
  });

  group('changes tab', () {
    late FakeBridge bridge;
    late ProviderContainer container;

    Future<FakeSocket> pumpChanges(WidgetTester tester) async {
      bridge = FakeBridge();
      container = ProviderContainer(overrides: [
        bridgeClientProvider.overrideWithValue(BridgeClient(connector: bridge.connect, backoff: const [Duration.zero])),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
      ]);
      addTearDown(container.dispose);
      container.listen(bridgeStoreProvider, (_, _) {});
      await tester.runAsync(settle);
      final socket = bridge.sockets.last..welcome();
      await tester.runAsync(settle);
      await tester.pumpWidget(UncontrolledProviderScope(
        container: container,
        child: const MaterialApp(home: Scaffold(body: ChangesView(path: r'C:\p', sessionId: 'sess_1'))),
      ));
      await tester.pump();
      await tester.runAsync(settle);
      return socket;
    }

    testWidgets('shows uncommitted files and commits marked with their agent', (tester) async {
      final socket = await pumpChanges(tester);
      socket.reply(socket.lastRequest('git/status'), {
        'root': r'C:\p', 'branch': 'main', 'head': 'abc', 'upstream': 'origin/main', 'ahead': 1, 'behind': 0,
        'files': [
          {'path': 'src/a.txt', 'kind': 'modified', 'index': '.', 'worktree': 'M', 'additions': 3, 'deletions': 1},
          {'path': 'yeni.txt', 'kind': 'untracked', 'index': '?', 'worktree': '?', 'additions': 2},
        ],
        'truncated': false, 'clean': false,
      });
      socket.reply(socket.lastRequest('git/log'), {
        'commits': [
          {'hash': 'aaaaaaaaaaaa', 'shortHash': 'aaaaaaa', 'author': 'Eren', 'subject': 'feat: ajan commiti',
           'committedAt': '2026-11-30T06:55:35+03:00', 'files': 2, 'additions': 10, 'deletions': 0,
           'sessions': [{'sessionId': 'sess_1', 'agent': 'codex'}]},
          {'hash': 'bbbbbbbbbbbb', 'shortHash': 'bbbbbbb', 'author': 'Eren', 'subject': 'elle commit',
           'files': 1, 'sessions': []},
        ],
        'hasMore': true,
      });
      await tester.runAsync(settle);
      await tester.pump();
      expect(find.text(S.uncommittedChanges(2)), findsOneWidget);
      expect(find.text('a.txt'), findsOneWidget);
      expect(find.text('main'), findsOneWidget);
      expect(find.text('feat: ajan commiti'), findsOneWidget);
      expect(find.text(S.thisSession), findsOneWidget); // only the commit made during this session
      expect(find.text(S.olderCommits), findsOneWidget);
      await tester.pump(const Duration(minutes: 2)); // let request timeouts lapse
    });

    testWidgets('a folder outside git says so', (tester) async {
      final socket = await pumpChanges(tester);
      socket.replyError(socket.lastRequest('git/status'), RpcErrorCode.notARepository, 'git deposu değil');
      socket.replyError(socket.lastRequest('git/log'), RpcErrorCode.notARepository, 'git deposu değil');
      await tester.runAsync(settle);
      await tester.pump();
      expect(find.text(S.notARepository), findsOneWidget);
      await tester.pump(const Duration(minutes: 2));
    });
  });
}
