/// The connection to the kumanda bridge (bridge/SCHEMA.md).
///
/// Handles the `initialize` handshake with the token, reconnects with backoff
/// when the connection drops, resumes from the last seen `seq`, skips events
/// it has already seen, tells which approvals are still pending after a
/// reconnect, and correlates JSON-RPC requests with their responses.
///
/// Plain Dart: no Flutter imports, so it can be unit tested with a fake socket.
library;

import 'dart:async';
import 'dart:io' show HttpException, SocketException, WebSocketException;
import 'dart:math' as math;

import 'git_models.dart';
import 'json.dart';
import 'jsonrpc.dart';
import 'models.dart';
import 'pairing.dart';
import 'transport.dart';

const clientName = 'kumanda-android';
const clientVersion = '0.1.0';

enum BridgePhase {
  /// No pairing, nothing to connect to.
  idle,
  connecting,
  connected,

  /// Not connected; the next attempt is due at [BridgeStatus.retryAt].
  waiting,

  /// The bridge refused the token. Retrying will not help; pair again.
  authFailed,
}

class BridgeStatus {
  const BridgeStatus(this.phase, {this.attempt = 0, this.retryAt, this.error, this.address});

  static const idle = BridgeStatus(BridgePhase.idle);

  final BridgePhase phase;

  /// Failed attempts since the last successful connection.
  final int attempt;
  final DateTime? retryAt;

  /// Technical detail of the last failure, for display.
  final String? error;

  /// The address in use while connected.
  final BridgeAddress? address;

  bool get isConnected => phase == BridgePhase.connected;
}

sealed class BridgeEvent {
  const BridgeEvent();
}

/// Handshake done. The replay and then the re-sent approvals follow.
final class BridgeConnected extends BridgeEvent {
  const BridgeConnected(this.result);
  final InitializeResult result;
}

final class SessionUpdateReceived extends BridgeEvent {
  const SessionUpdateReceived(this.notification, {required this.replayed});
  final SessionNotification notification;

  /// Sent as replay right after a handshake rather than live.
  final bool replayed;
}

final class PermissionRequestReceived extends BridgeEvent {
  const PermissionRequestReceived(this.request, {required this.resent});
  final PermissionRequest request;

  /// Re-sent after a handshake because it is still pending.
  final bool resent;
}

/// Every approval still pending on the bridge has been (re)sent since the
/// last handshake. Approvals the app holds outside [pendingIds] were resolved
/// while it was away and can be dropped.
final class PendingPermissionsSynced extends BridgeEvent {
  const PendingPermissionsSynced(this.pendingIds);
  final Set<String> pendingIds;
}

/// The bridge's event log does not continue the one this client followed
/// (its database was replaced). Locally kept events are stale; the client
/// reconnects and gets a fresh replay.
final class BridgeHistoryReset extends BridgeEvent {
  const BridgeHistoryReset();
}

class BridgeDisconnectedException implements Exception {
  const BridgeDisconnectedException();

  @override
  String toString() => 'BridgeDisconnectedException: not connected to the bridge';
}

enum _Outcome { failed, lost, authFailed, restart }

/// State of one WebSocket connection; a reconnect gets a new one.
class _Connection {
  _Connection(this.socket, this.generation, this.address);

  final BridgeSocket socket;
  final int generation;
  final BridgeAddress address;
  Object? initId;
  bool ready = false;
  bool authRejected = false;
  bool restart = false;
  int replayLeft = 0;
  int resendLeft = 0;
  final Set<String> resent = {};
  final Map<Object, Completer<Object?>> pending = {};
}

class BridgeClient {
  BridgeClient({
    SocketConnector? connector,
    List<Duration>? backoff,
    this.handshakeTimeout = const Duration(seconds: 15),
    this.requestTimeout = const Duration(seconds: 60),
    DateTime Function()? now,
  }) : _connector = connector ?? connectIoSocket,
       _backoff = backoff ?? defaultBackoff,
       _now = now ?? DateTime.now;

  static const defaultBackoff = [
    Duration(seconds: 1),
    Duration(seconds: 2),
    Duration(seconds: 5),
    Duration(seconds: 10),
    Duration(seconds: 20),
    Duration(seconds: 30),
  ];

  final SocketConnector _connector;
  final List<Duration> _backoff;
  final Duration handshakeTimeout;
  final Duration requestTimeout;
  final DateTime Function() _now;

  final _events = StreamController<BridgeEvent>.broadcast();
  final _statuses = StreamController<BridgeStatus>.broadcast();
  BridgeStatus _status = BridgeStatus.idle;

  Pairing? _pairing;
  int? _lastSeq;
  int _generation = 0;
  bool _running = false;
  bool _disposed = false;
  Completer<void>? _wake;
  _Connection? _current;
  String? _lastError;
  int _nextId = 1;

  /// Everything the bridge sends, in order. Listen before [connect].
  Stream<BridgeEvent> get events => _events.stream;

  Stream<BridgeStatus> get statusChanges => _statuses.stream;
  BridgeStatus get status => _status;
  Pairing? get pairing => _pairing;

  /// The newest `seq` seen; sent as `lastSeq` when reconnecting.
  int? get lastSeq => _lastSeq;
  bool get isConnected => _current?.ready ?? false;

  // ------------------------------------------------------------- lifecycle

  /// Connects to [pairing] and keeps reconnecting until [disconnect].
  void connect(Pairing pairing) {
    if (_disposed) return;
    if (pairing == _pairing && _running) {
      retryNow();
      return;
    }
    if (pairing != _pairing) _lastSeq = null; // another bridge: its seq numbers mean nothing here
    _pairing = pairing;
    final generation = ++_generation;
    _running = true;
    retryNow();
    unawaited(_closeCurrent());
    unawaited(_run(generation));
  }

  Future<void> disconnect() async {
    _pairing = null;
    _lastSeq = null;
    _generation++;
    _running = false;
    retryNow();
    await _closeCurrent();
    _setStatus(BridgeStatus.idle);
  }

  /// Skips the backoff wait, e.g. when the app comes back to the foreground.
  void retryNow() {
    final wake = _wake;
    if (wake != null && !wake.isCompleted) wake.complete();
  }

  Future<void> dispose() async {
    _disposed = true;
    await disconnect();
    await _events.close();
    await _statuses.close();
  }

  bool _isCurrent(int generation) => generation == _generation && !_disposed && _pairing != null;

  Future<void> _run(int generation) async {
    var attempt = 0;
    try {
      while (_isCurrent(generation)) {
        _setStatus(BridgeStatus(BridgePhase.connecting, attempt: attempt, error: _lastError));
        final outcome = await _connectOnce(_pairing!, generation);
        if (!_isCurrent(generation)) return;
        switch (outcome) {
          case _Outcome.authFailed:
            _setStatus(BridgeStatus(BridgePhase.authFailed, error: _lastError));
            return;
          case _Outcome.restart:
            attempt = 0;
            continue;
          case _Outcome.lost:
            attempt = 0;
          case _Outcome.failed:
            break;
        }
        final delay = _backoff[math.min(attempt, _backoff.length - 1)];
        attempt++;
        _setStatus(
          BridgeStatus(BridgePhase.waiting, attempt: attempt, retryAt: _now().add(delay), error: _lastError),
        );
        await _sleep(delay);
      }
    } finally {
      if (generation == _generation) _running = false;
    }
  }

  /// Opens a socket to the first of the pairing's addresses that answers, in
  /// their order (Tailscale first, then local). Null when none did.
  Future<(BridgeSocket, BridgeAddress)?> _open(Pairing pairing, int generation) async {
    final failures = <String>[];
    for (final address in pairing.addresses) {
      if (!_isCurrent(generation)) return null;
      try {
        return (await _connector(address.webSocketUri), address);
      } catch (e) {
        failures.add(pairing.addresses.length == 1 ? _describe(e) : '${address.label}: ${_describe(e)}');
      }
    }
    _lastError = failures.join(' · ');
    return null;
  }

  Future<_Outcome> _connectOnce(Pairing pairing, int generation) async {
    final opened = await _open(pairing, generation);
    if (opened == null) return _Outcome.failed;
    final (socket, address) = opened;
    if (!_isCurrent(generation)) {
      unawaited(socket.close());
      return _Outcome.failed;
    }
    final conn = _Connection(socket, generation, address);
    _current = conn;
    final done = Completer<void>();
    final subscription = socket.messages.listen(
      (text) => _handleFrame(conn, text),
      onError: (Object e) => _lastError = _describe(e),
      onDone: () {
        if (!done.isCompleted) done.complete();
      },
    );
    final initId = _nextId++;
    conn.initId = initId;
    final sent = _send(
      conn,
      encodeRequest(initId, 'initialize', {
        'token': pairing.token,
        'lastSeq': _lastSeq,
        'clientInfo': {'name': clientName, 'version': clientVersion},
      }),
    );
    if (!sent) unawaited(socket.close());
    final handshakeTimer = Timer(handshakeTimeout, () {
      if (!conn.ready) {
        _lastError = 'initialize timed out';
        unawaited(socket.close());
      }
    });
    await done.future;
    handshakeTimer.cancel();
    await subscription.cancel();
    if (identical(_current, conn)) _current = null;
    for (final completer in conn.pending.values) {
      if (!completer.isCompleted) completer.completeError(const BridgeDisconnectedException());
    }
    conn.pending.clear();

    if (conn.authRejected || socket.closeCode == BridgeCloseCode.unauthorized) {
      _lastError ??= 'unauthorized';
      return _Outcome.authFailed;
    }
    if (conn.restart) return _Outcome.restart;
    if (conn.ready) {
      _lastError = 'connection closed (${socket.closeCode ?? 'no code'})';
      return _Outcome.lost;
    }
    return _Outcome.failed;
  }

  Future<void> _closeCurrent() async {
    final conn = _current;
    _current = null;
    if (conn != null) await conn.socket.close();
  }

  Future<void> _sleep(Duration delay) async {
    final wake = Completer<void>();
    _wake = wake;
    final timer = Timer(delay, () {
      if (!wake.isCompleted) wake.complete();
    });
    await wake.future;
    timer.cancel();
    if (identical(_wake, wake)) _wake = null;
  }

  void _setStatus(BridgeStatus status) {
    _status = status;
    if (!_statuses.isClosed) _statuses.add(status);
  }

  void _emit(BridgeEvent event) {
    if (!_events.isClosed) _events.add(event);
  }

  bool _send(_Connection conn, String text) {
    try {
      conn.socket.send(text);
      return true;
    } catch (e) {
      _lastError = _describe(e);
      return false;
    }
  }

  static String _describe(Object error) => switch (error) {
    TimeoutException() => 'timed out',
    SocketException(:final osError, :final message) => osError?.message ?? message,
    WebSocketException(:final message) => message,
    HttpException(:final message) => message,
    _ => '$error',
  };

  // ----------------------------------------------------------- incoming

  void _handleFrame(_Connection conn, String text) {
    if (conn.generation != _generation || _disposed) return;
    final RpcMessage message;
    try {
      message = RpcMessage.parse(text);
    } on FormatException {
      return; // not ours to understand; the bridge only sends JSON-RPC
    }
    switch (message) {
      case RpcResponse():
        _handleResponse(conn, message);
      case RpcNotification(method: 'session/update', :final params):
        _handleUpdate(conn, params);
      case RpcNotification():
        break;
      case RpcRequest(method: 'session/request_permission'):
        _handlePermissionRequest(conn, message);
      case RpcRequest(:final id, :final method):
        _send(conn, encodeError(id, RpcErrorCode.methodNotFound, 'unknown method: $method'));
    }
  }

  void _handleResponse(_Connection conn, RpcResponse response) {
    if (!conn.ready && response.id == conn.initId) {
      final error = response.error;
      if (error != null) {
        conn.authRejected = error.code == RpcErrorCode.authRequired;
        _lastError = error.message;
        unawaited(conn.socket.close());
        return;
      }
      try {
        _onInitialized(conn, InitializeResult.fromJson(asJson(response.result, 'result')));
      } on FormatException catch (e) {
        _lastError = 'unreadable initialize result: ${e.message}';
        unawaited(conn.socket.close());
      }
      return;
    }
    final completer = conn.pending.remove(response.id);
    if (completer == null || completer.isCompleted) return;
    final error = response.error;
    if (error != null) {
      completer.completeError(RpcException(error.code, error.message));
    } else {
      completer.complete(response.result);
    }
  }

  void _onInitialized(_Connection conn, InitializeResult result) {
    final last = _lastSeq;
    if (last != null && result.latestSeq < last) {
      // The bridge counts from scratch: start over with a full replay.
      _lastSeq = null;
      conn.restart = true;
      _emit(const BridgeHistoryReset());
      unawaited(conn.socket.close());
      return;
    }
    conn.ready = true;
    conn.replayLeft = result.replayCount;
    conn.resendLeft = result.pendingPermissions;
    _lastError = null;
    _setStatus(BridgeStatus(BridgePhase.connected, address: conn.address));
    _emit(BridgeConnected(result));
    if (conn.resendLeft == 0) _emit(const PendingPermissionsSynced({}));
  }

  void _handleUpdate(_Connection conn, Json params) {
    if (!conn.ready) return;
    final replayed = conn.replayLeft > 0;
    if (replayed) conn.replayLeft--;
    final SessionNotification notification;
    try {
      notification = SessionNotification.fromJson(params);
    } on FormatException {
      return;
    }
    final last = _lastSeq;
    if (last != null && notification.seq <= last) return; // seen already
    _lastSeq = notification.seq;
    _emit(SessionUpdateReceived(notification, replayed: replayed));
  }

  void _handlePermissionRequest(_Connection conn, RpcRequest message) {
    if (!conn.ready) return;
    final resent = conn.resendLeft > 0;
    if (resent) conn.resendLeft--;
    try {
      final request = PermissionRequest.fromRpc(message.id, message.params);
      if (resent) conn.resent.add(request.permissionId);
      _emit(PermissionRequestReceived(request, resent: resent));
    } on FormatException {
      // Unreadable: leave it to other clients or the timeout rather than deny blindly.
    }
    if (resent && conn.resendLeft == 0) _emit(PendingPermissionsSynced(Set.of(conn.resent)));
  }

  // ------------------------------------------------------------- requests

  /// Sends a request and waits for its result.
  ///
  /// Throws [RpcException] for an error response, [BridgeDisconnectedException]
  /// when not connected or the connection drops first, and [TimeoutException].
  Future<Object?> request(String method, Json params, {Duration? timeout, bool waitForever = false}) {
    final conn = _current;
    if (conn == null || !conn.ready) return Future.error(const BridgeDisconnectedException());
    final id = _nextId++;
    final completer = Completer<Object?>();
    conn.pending[id] = completer;
    if (!_send(conn, encodeRequest(id, method, params))) {
      conn.pending.remove(id);
      return Future.error(const BridgeDisconnectedException());
    }
    final future = completer.future.catchError(
      (Object e) => throw e is RpcException ? RpcException(e.code, e.message, method: method) : e,
    );
    if (waitForever) return future;
    final limit = timeout ?? requestTimeout;
    return future.timeout(
      limit,
      onTimeout: () {
        conn.pending.remove(id);
        throw TimeoutException('$method timed out', limit);
      },
    );
  }

  /// Answers a `session/request_permission`. False when not connected.
  bool answerPermission(PermissionRequest request, PermissionDecision decision, {String? note}) {
    final conn = _current;
    if (conn == null || !conn.ready) return false;
    return _send(conn, encodeResult(request.rpcId, permissionAnswer(decision, note: note)));
  }

  /// Null [backend], [model] or [effort] leave the choice to the bridge and the agent.
  Future<NewSessionResult> newSession({
    required String cwd,
    String? agent,
    String? backend,
    String? model,
    String? effort,
  }) async {
    final result = await request('session/new', {
      'cwd': cwd,
      'agent': ?agent,
      'backend': ?backend,
      'model': ?model,
      'effort': ?effort,
    }, timeout: const Duration(minutes: 2));
    return NewSessionResult.fromJson(asJson(result, 'result'));
  }

  /// Fresh agent statuses and IDEs; [refresh] waits for the CLIs to list their models again.
  Future<AgentsListing> listAgents({bool refresh = false}) async {
    final result = await request('agents/list', {
      if (refresh) 'refresh': true,
    }, timeout: refresh ? const Duration(minutes: 2) : null);
    return AgentsListing.fromJson(asJson(result, 'result'));
  }

  /// Sets the session's approval mode (`ask`, `edits`, `all`) for `turn`, `30m` or `session`.
  Future<ApprovalModeInfo> setApprovalMode(String sessionId, String mode, {String? duration}) async =>
      ApprovalModeInfo.fromJson(
        asJson(
          await request('session/set_approval_mode', {'sessionId': sessionId, 'mode': mode, 'duration': ?duration}),
          'result',
        ),
      );

  /// Opens [path] in the PC's [ide] (one of `initialize.ides`).
  Future<void> openInIde(String path, String ide) => request('ide/open', {'path': path, 'ide': ide});

  Future<GitStatus> gitStatus(String path) async =>
      GitStatus.fromJson(asJson(await request('git/status', {'path': path}), 'result'));

  Future<GitLogPage> gitLog(String path, {int? limit, int skip = 0}) async => GitLogPage.fromJson(
    asJson(await request('git/log', {'path': path, 'limit': ?limit, if (skip > 0) 'skip': skip}), 'result'),
  );

  /// A commit's changes, or the working tree's when [commit] is null; [file] narrows it to one file.
  Future<GitDiff> gitDiff(String path, {String? commit, String? file}) async => GitDiff.fromJson(
    asJson(await request('git/diff', {'path': path, 'commit': ?commit, 'file': ?file}), 'result'),
  );

  /// Resolves when the turn ends (ACP). The same outcome also arrives as a
  /// `turn_end` event, which is what the UI should rely on.
  Future<PromptResult> prompt(String sessionId, String text) async {
    final result = await request('session/prompt', {
      'sessionId': sessionId,
      'prompt': [
        {'type': 'text', 'text': text},
      ],
    }, waitForever: true);
    return PromptResult.fromJson(asJson(result, 'result'));
  }

  Future<bool> cancel(String sessionId) async {
    final result = await request('session/cancel', {'sessionId': sessionId});
    return optBool(asJson(result, 'result'), 'cancelled') ?? false;
  }

  Future<void> closeSession(String sessionId) =>
      request('session/close', {'sessionId': sessionId}, timeout: const Duration(minutes: 1));

  Future<List<SessionInfo>> listSessions() async {
    final result = asJson(await request('session/list', const {}), 'result');
    return [for (final session in optList(result, 'sessions')) SessionInfo.fromJson(asJson(session, 'session'))];
  }

  Future<FolderListing> listFolders([String? path]) async {
    final result = await request('folders/list', {'path': ?path});
    return FolderListing.fromJson(asJson(result, 'result'));
  }

  Future<SessionHistoryPage> sessionHistory(String sessionId, {int? beforeSeq, int? limit}) async {
    final result = await request('session/history', {
      'sessionId': sessionId,
      'beforeSeq': ?beforeSeq,
      'limit': ?limit,
    });
    return SessionHistoryPage.fromJson(asJson(result, 'result'));
  }
}
