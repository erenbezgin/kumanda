import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';

import '../support/fake_bridge.dart';

Json session(String id, String state) => {
  'sessionId': id,
  'agent': 'claude',
  'cwd': 'C:\\projeler\\$id',
  'state': state,
  'createdAt': '2026-11-29T15:17:53.112Z',
};

Json stateUpdate(int seq, String sessionId, Json update) => {
  'jsonrpc': '2.0',
  'method': 'session/update',
  'params': {'sessionId': sessionId, 'seq': seq, 'ts': '2026-11-29T15:20:00.000Z', 'update': update},
};

void main() {
  late FakeBridge bridge;
  late ProviderContainer container;

  BridgeState state() => container.read(bridgeStoreProvider);
  BridgeStore store() => container.read(bridgeStoreProvider.notifier);

  setUp(() async {
    bridge = FakeBridge();
    container = ProviderContainer(
      overrides: [
        bridgeClientProvider.overrideWithValue(BridgeClient(connector: bridge.connect, backoff: const [Duration.zero])),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(pairing)),
      ],
    );
    addTearDown(container.dispose);
    container.listen(bridgeStoreProvider, (_, _) {});
    await settle();
  });

  Future<FakeSocket> welcomed({List<Json> sessions = const [], int pending = 0}) async {
    final socket = bridge.sockets.last;
    socket.welcome(sessions: sessions, pending: pending);
    await settle();
    return socket;
  }

  test('connects to the saved pairing and mirrors the session list', () async {
    expect(bridge.sockets, hasLength(1));
    expect(bridge.sockets.single.initialize['params'], containsPair('token', token));
    await welcomed(sessions: [session('a', 'idle'), session('b', 'closed')]);
    expect(state().sessions.keys, containsAll(['a', 'b']));
    expect(state().sessions['b']!.isOpen, isFalse);
  });

  test('state events update sessions, including ones started elsewhere', () async {
    final socket = await welcomed(sessions: [session('a', 'idle')]);
    socket
      ..push(stateUpdate(1, 'a', {'sessionUpdate': 'session_state', 'state': 'running'}))
      ..push(stateUpdate(2, 'c', {'sessionUpdate': 'session_state', 'state': 'idle', 'cwd': r'C:\x', 'agent': 'claude'}))
      ..push(stateUpdate(3, 'a', {'sessionUpdate': 'session_state', 'state': 'closed', 'reason': 'client'}));
    await settle();
    expect(state().sessions['a']!.state, SessionState.closed);
    expect(state().sessions['a']!.closeReason, 'client');
    expect(state().sessions['c']!.cwd, r'C:\x');
    expect(state().timeline('a').events.map((e) => e.seq), [1, 3]);
  });

  test('a session started now knows whether a check is defined', () async {
    final socket = await welcomed();
    Map<String, Object?> idle(bool? defined) => {
      'sessionUpdate': 'session_state',
      'state': 'idle',
      if (defined != null) 'verification': {'defined': defined},
    };
    socket.push(stateUpdate(1, 'n', idle(true)));
    await settle();
    expect(state().sessions['n']!.verification.defined, isTrue);
    socket.push(stateUpdate(2, 'n', {'sessionUpdate': 'session_state', 'state': 'running'}));
    await settle();
    expect(state().sessions['n']!.verification.defined, isTrue);
    socket.push(stateUpdate(3, 'n', idle(false)));
    await settle();
    expect(state().sessions['n']!.verification.defined, isFalse);
  });

  test('approval mode: set from the app and followed from events', () async {
    final socket = await welcomed(sessions: [session('a', 'idle')]);
    final set = store().setApprovalMode('a', 'edits', duration: 'turn');
    await settle();
    final request = socket.lastRequest('session/set_approval_mode');
    expect(request['params'], {'sessionId': 'a', 'mode': 'edits', 'duration': 'turn'});
    socket.reply(request, {'mode': 'edits', 'duration': 'turn', 'expiresAt': null});
    await set;
    expect(state().sessions['a']!.approvalMode.mode, 'edits');
    socket.push(stateUpdate(1, 'a', {'sessionUpdate': 'approval_mode', 'mode': 'ask', 'duration': null,
                                     'expiresAt': null, 'reason': 'turn_end'}));
    await settle();
    expect(state().sessions['a']!.approvalMode.isAuto, isFalse);
  });

  test('approvals: answered, confirmed by permission_resolved, dropped when stale', () async {
    final socket = await welcomed(sessions: [session('a', 'running')]);
    socket.askPermission('perm_a', sessionId: 'a');
    await settle();
    final approval = state().approvalsFor('a').single;
    expect(approval.sent, isNull);

    expect(store().answer(approval, PermissionDecision.deny, note: 'hayır'), isTrue);
    expect(state().approvals['perm_a']!.sent, PermissionDecision.deny);
    expect(socket.sent.last['id'], 'perm_a');

    socket.push(
      stateUpdate(5, 'a', {
        'sessionUpdate': 'permission_resolved',
        'permissionId': 'perm_a',
        'optionId': 'deny',
        'decidedBy': 'client',
      }),
    );
    await settle();
    expect(state().approvals, isEmpty);

    // perm_b is answered by someone else while this phone is offline.
    socket.askPermission('perm_b', sessionId: 'a');
    await settle();
    expect(state().approvals.keys, ['perm_b']);
    socket.drop();
    await settle();
    final again = bridge.sockets.last;
    expect(again.initialize['params'], containsPair('lastSeq', 5));
    again.welcome(sessions: [session('a', 'running')], pending: 0);
    await settle();
    expect(state().approvals, isEmpty);
  });

  test('an answer lost in a drop comes back as unanswered', () async {
    final socket = await welcomed(sessions: [session('a', 'running')]);
    socket.askPermission('perm_c', sessionId: 'a');
    await settle();
    store().answer(state().approvals['perm_c']!, PermissionDecision.allow);
    socket.drop();
    await settle();
    final again = bridge.sockets.last
      ..welcome(sessions: [session('a', 'running')], pending: 1)
      ..askPermission('perm_c', sessionId: 'a');
    await settle();
    expect(again.closed, isFalse);
    expect(state().approvals['perm_c']!.sent, isNull);
  });

  test('agent statuses arrive with initialize; open sessions sharing a folder are found', () async {
    final socket = bridge.sockets.last;
    socket.push({
      'jsonrpc': '2.0',
      'id': socket.initialize['id'],
      'result': {
        'latestSeq': 0,
        'replay': {'count': 0, 'truncated': false},
        'pendingPermissions': 0,
        'agents': [
          {'id': 'claude', 'title': 'Claude Code', 'status': 'available', 'message': 'Hazır'},
          {'id': 'codex', 'title': 'Codex', 'status': 'not_installed', 'message': 'yok'},
        ],
        'sessions': [
          {...session('a', 'idle'), 'agent': 'claude', 'cwd': r'C:\projeler\app'},
          {...session('b', 'running'), 'agent': 'codex', 'cwd': 'c:/Projeler/App/'},
          {...session('c', 'closed'), 'agent': 'gemini', 'cwd': r'C:\projeler\app'},
          {...session('d', 'idle'), 'agent': 'claude', 'cwd': r'C:\projeler\other'},
        ],
      },
    });
    await settle();
    expect(state().agents.map((a) => a.id), ['claude', 'codex']);
    expect(state().agent('codex')!.isAvailable, isFalse);
    // Same folder despite case and slashes; closed sessions and other folders do not count.
    expect(state().openSessionsIn(r'C:\projeler\app', except: 'a').map((s) => s.sessionId), ['b']);
    expect(sameFolder(r'C:\projeler\app', r'C:\projeler\app2'), isFalse);
  });

  test('history pages merge into the timeline', () async {
    final socket = await welcomed(sessions: [session('a', 'closed')]);
    final loading = store().loadHistory('a');
    await settle();
    final request = socket.lastRequest('session/history');
    expect(request['params'], {'sessionId': 'a'});
    socket.reply(request, {
      'events': [
        (stateUpdate(1, 'a', {'sessionUpdate': 'session_state', 'state': 'idle', 'cwd': r'C:\a'})['params']),
        (stateUpdate(2, 'a', {
          'sessionUpdate': 'agent_message_chunk',
          'content': {'type': 'text', 'text': 'merhaba'},
        })['params']),
      ],
      'hasMore': true,
    });
    await loading;
    final timeline = state().timeline('a');
    expect(timeline.historyLoaded, isTrue);
    expect(timeline.hasOlder, isTrue);
    expect(timeline.events.map((e) => e.seq), [1, 2]);
  });

  test('atPc comes from initialize and tracks presence/changed events', () async {
    expect(state().atPc, isFalse);
    final socket = bridge.sockets.last;
    socket.push({
      'jsonrpc': '2.0',
      'id': socket.initialize['id'],
      'result': {
        'latestSeq': 0,
        'replay': {'count': 0, 'truncated': false},
        'pendingPermissions': 0,
        'presence': {'atPc': true},
        'sessions': [session('a', 'idle')],
      },
    });
    await settle();
    expect(state().atPc, isTrue);

    socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': false}});
    await settle();
    expect(state().atPc, isFalse);

    socket.push({'jsonrpc': '2.0', 'method': 'presence/changed', 'params': {'atPc': true}});
    await settle();
    expect(state().atPc, isTrue);

    socket.drop();
    await settle();
    bridge.sockets.last.welcome(sessions: [session('a', 'idle')]);
    await settle();
    expect(state().atPc, isFalse);
  });

  test('removing the pairing disconnects and clears the mirror', () async {
    final socket = await welcomed(sessions: [session('a', 'idle')]);
    await container.read(pairingProvider.notifier).forget();
    await settle();
    expect(socket.closed, isTrue);
    expect(state().sessions, isEmpty);
    expect(container.read(bridgeStatusProvider).phase, BridgePhase.idle);
  });
}
