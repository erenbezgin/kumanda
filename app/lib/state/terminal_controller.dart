/// State and protocol coordination for the phone terminal (TASARIM.md §5).
///
/// The unlock grant lives strictly in memory and is dropped as soon as the
/// bridge locks the terminal, the app stays in the background for more than
/// 60 seconds, the screen turns off, the switch turns off, or the pairing is
/// deleted. After a brief disconnect while still unlocked, reconnect resumes
/// in the exact order: `initialize` -> `unlock {grant}` -> `terminal/list` ->
/// `attach {fromOffset: lastEnd}`.
///
/// Offsets come exclusively from the bridge's `offset`/`end` fields, never from
/// Dart string lengths. Terminal content is never logged or sent to
/// notifications.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:xterm/xterm.dart';

import '../l10n/strings.dart';
import '../protocol/bridge_client.dart';
import '../protocol/file_models.dart';
import '../protocol/jsonrpc.dart';
import '../protocol/pairing.dart';
import '../protocol/terminal_models.dart';
import 'bridge_store.dart';
import 'providers.dart';
import 'terminal_key_platform.dart';

/// Injectable clock for tests (background lock timer).
final terminalClockProvider = Provider<DateTime Function()>((ref) => DateTime.now);

/// Injectable idle delay before sending a trailing `terminal/ack`.
final terminalAckIdleDelayProvider = Provider<Duration>(
  (ref) => const Duration(milliseconds: 150),
);

enum TerminalLockReason {
  unlockRequired,
  idle,
  switchedOff,
  tokenRotated,
  background,
  screenOff,
  notPaired,
  keyInvalidated,
  tooManyAttempts,
  badProof,
  insecureTransport,
  elevated,
}

/// Converts a single ASCII character when sticky Ctrl is armed.
///
/// Returns `null` when [data] is empty or not a single Ctrl-modifiable unit.
String? applyStickyCtrl(String data) {
  if (data.length != 1) return null;
  final code = data.codeUnitAt(0);
  if (code >= 0x61 && code <= 0x7A) {
    return String.fromCharCode(code - 0x60); // a-z -> 0x01..0x1A
  }
  if (code >= 0x41 && code <= 0x5A) {
    return String.fromCharCode(code - 0x40); // A-Z -> 0x01..0x1A
  }
  if (code >= 0x5B && code <= 0x5F) {
    return String.fromCharCode(code - 0x40); // [\]^_ -> 0x1B..0x1F
  }
  if (code == 0x20 || code == 0x40) {
    return '\x00'; // space / @ -> NUL
  }
  return null;
}

class TerminalTabState {
  TerminalTabState({
    required this.terminalId,
    required this.cwd,
    required this.terminal,
    required this.cols,
    required this.rows,
    this.shell = 'powershell',
    this.createdAt,
    this.exited = false,
    this.exitCode,
    this.exitReason,
    this.lastEnd = 0,
    this.lastAckedOffset = 0,
    this.hasReceivedOutput = false,
    this.gapBytes = 0,
  });

  final String terminalId;
  final String cwd;
  final String shell;
  final DateTime? createdAt;
  Terminal terminal;
  int cols;
  int rows;
  bool exited;
  int? exitCode;
  String? exitReason;

  /// Received bridge offsets (UTF-8 bytes since open), never computed locally.
  int lastEnd;
  int lastAckedOffset;
  bool hasReceivedOutput;

  /// Most recent gap size (> 0 when the emulator was reset after overflow).
  int gapBytes;
  Timer? ackIdleTimer;

  /// The size the view asked for last; sent again after attaching, because the
  /// bridge takes sizes only from the connection the tab is attached to.
  int? viewCols;
  int? viewRows;
  bool attached = false;

  void cancelAckTimer() {
    ackIdleTimer?.cancel();
    ackIdleTimer = null;
  }
}

class TerminalState {
  const TerminalState({
    this.keySupported,
    this.hasKey,
    this.loadingKeyStatus = false,
    this.unlocked = false,
    this.unlocking = false,
    this.lockReason,
    this.lastError,
    this.tabs = const [],
    this.activeTerminalId,
    this.ctrlSticky = false,
    this.idleSeconds = TerminalFeatures.defaultIdleSeconds,
    this.maxTabs = TerminalFeatures.defaultMaxTabs,
    this.revision = 0,
  });

  /// Null until `isSupported()` completes.
  final bool? keySupported;

  /// Null until `hasKey()` completes.
  final bool? hasKey;
  final bool loadingKeyStatus;
  final bool unlocked;
  final bool unlocking;
  final TerminalLockReason? lockReason;
  final String? lastError;
  final List<TerminalTabState> tabs;
  final String? activeTerminalId;
  final bool ctrlSticky;
  final int idleSeconds;
  final int maxTabs;

  /// Incremented whenever a tab's internal mutable fields (e.g. `terminal`
  /// after a gap reset, `exited`) change so listeners rebuild.
  final int revision;

  TerminalTabState? get activeTab {
    if (tabs.isEmpty) return null;
    if (activeTerminalId != null) {
      for (final tab in tabs) {
        if (tab.terminalId == activeTerminalId) return tab;
      }
    }
    return tabs.first;
  }

  TerminalState copyWith({
    Object? keySupported = _keep,
    Object? hasKey = _keep,
    bool? loadingKeyStatus,
    bool? unlocked,
    bool? unlocking,
    Object? lockReason = _keep,
    Object? lastError = _keep,
    List<TerminalTabState>? tabs,
    Object? activeTerminalId = _keep,
    bool? ctrlSticky,
    int? idleSeconds,
    int? maxTabs,
    int? revision,
  }) => TerminalState(
    keySupported: identical(keySupported, _keep) ? this.keySupported : keySupported as bool?,
    hasKey: identical(hasKey, _keep) ? this.hasKey : hasKey as bool?,
    loadingKeyStatus: loadingKeyStatus ?? this.loadingKeyStatus,
    unlocked: unlocked ?? this.unlocked,
    unlocking: unlocking ?? this.unlocking,
    lockReason: identical(lockReason, _keep) ? this.lockReason : lockReason as TerminalLockReason?,
    lastError: identical(lastError, _keep) ? this.lastError : lastError as String?,
    tabs: tabs ?? this.tabs,
    activeTerminalId: identical(activeTerminalId, _keep)
        ? this.activeTerminalId
        : activeTerminalId as String?,
    ctrlSticky: ctrlSticky ?? this.ctrlSticky,
    idleSeconds: idleSeconds ?? this.idleSeconds,
    maxTabs: maxTabs ?? this.maxTabs,
    revision: revision ?? this.revision,
  );
}

const _keep = Object();

final terminalControllerProvider = NotifierProvider<TerminalController, TerminalState>(
  TerminalController.new,
);

class TerminalController extends Notifier<TerminalState> {
  late BridgeClient _client;
  late TerminalKeyPlatform _keyPlatform;
  late DateTime Function() _clock;
  late Duration _ackIdleDelay;

  final List<StreamSubscription<dynamic>> _subscriptions = [];
  final Map<String, TerminalTabState> _tabs = {};

  /// Held strictly in memory; cleared immediately on every lock.
  String? _grant;
  TerminalFeatures _features = TerminalFeatures.defaults;
  int _lockGeneration = 0;
  bool _resuming = false;
  bool _writingOutput = false;
  bool _bypassOutputTransform = false;
  bool _disposed = false;
  DateTime? _backgroundedAt;
  Timer? _backgroundTimer;

  @override
  TerminalState build() {
    _client = ref.watch(bridgeClientProvider);
    _keyPlatform = ref.watch(terminalKeyPlatformProvider);
    _clock = ref.watch(terminalClockProvider);
    _ackIdleDelay = ref.watch(terminalAckIdleDelayProvider);
    _features = ref.read(bridgeStoreProvider).features.terminal;
    _disposed = false;
    _grant = null;
    _backgroundedAt = null;
    _backgroundTimer?.cancel();
    _backgroundTimer = null;

    _subscriptions.addAll([
      _client.events.listen(_onBridgeEvent),
      _keyPlatform.screenOff.listen((_) => lock(TerminalLockReason.screenOff)),
    ]);

    ref.listen<AsyncValue<Pairing?>>(pairingProvider, (previous, next) {
      if (!next.hasValue) return;
      final pairing = next.value;
      if (pairing == null || (previous != null && pairing != previous.value)) {
        _lockInternal(TerminalLockReason.unlockRequired, clearTabs: true);
        state = state.copyWith(hasKey: null);
      }
    });

    ref.onDispose(_dispose);

    return TerminalState(
      idleSeconds: _features.idleSeconds,
      maxTabs: _features.maxTabs,
    );
  }

  void _dispose() {
    _disposed = true;
    _grant = null;
    _backgroundTimer?.cancel();
    _backgroundTimer = null;
    for (final tab in _tabs.values) {
      tab.cancelAckTimer();
    }
    for (final sub in _subscriptions) {
      unawaited(sub.cancel());
    }
    _subscriptions.clear();
  }

  // ------------------------------------------------------------- key status

  Future<void> ensureKeyStatus({bool force = false}) async {
    if (_disposed) return;
    if (!force && state.keySupported != null && state.hasKey != null) return;
    state = state.copyWith(loadingKeyStatus: true);
    try {
      final supported = await _keyPlatform.isSupported();
      final hasKey = supported ? await _keyPlatform.hasKey() : false;
      if (_disposed) return;
      state = state.copyWith(
        keySupported: supported,
        hasKey: hasKey,
        loadingKeyStatus: false,
        lockReason: !hasKey && state.lockReason == TerminalLockReason.keyInvalidated
            ? TerminalLockReason.keyInvalidated
            : state.lockReason,
      );
    } catch (_) {
      if (_disposed) return;
      state = state.copyWith(
        keySupported: false,
        hasKey: false,
        loadingKeyStatus: false,
      );
    }
  }

  Future<bool> importKey(Uint8List keyBytes) async {
    if (_disposed) {
      keyBytes.fillRange(0, keyBytes.length, 0);
      return false;
    }
    try {
      await _keyPlatform.importKey(keyBytes);
      if (_disposed) return false;
      state = state.copyWith(
        keySupported: true,
        hasKey: true,
        lockReason: null,
        lastError: null,
      );
      return true;
    } on TerminalKeyException catch (e) {
      if (!_disposed) {
        state = state.copyWith(
          keySupported: e.kind == TerminalKeyErrorKind.unsupported ? false : state.keySupported,
          lastError: e.message,
        );
      }
      return false;
    } finally {
      keyBytes.fillRange(0, keyBytes.length, 0);
    }
  }

  Future<void> deleteKey() async {
    _lockInternal(TerminalLockReason.notPaired, clearTabs: true);
    try {
      await _keyPlatform.deleteKey();
    } catch (_) {}
    if (_disposed) return;
    state = state.copyWith(hasKey: false, lastError: null);
  }

  // ------------------------------------------------------- lifecycle & lock

  void onAppPaused() {
    if (_disposed) return;
    if (_backgroundedAt != null) return;
    _backgroundedAt = _clock();
    _backgroundTimer?.cancel();
    if (state.unlocked) {
      _backgroundTimer = Timer(
        terminalBackgroundLockAfter + const Duration(milliseconds: 1),
        () {
          if (_disposed || _backgroundedAt == null || !state.unlocked) return;
          lock(TerminalLockReason.background);
        },
      );
    }
  }

  void onAppResumed() {
    if (_disposed) return;
    _backgroundTimer?.cancel();
    _backgroundTimer = null;
    final pausedAt = _backgroundedAt;
    _backgroundedAt = null;
    if (pausedAt != null &&
        state.unlocked &&
        _clock().difference(pausedAt) > terminalBackgroundLockAfter) {
      lock(TerminalLockReason.background);
    }
  }

  void lock(TerminalLockReason reason, {bool clearTabs = false}) {
    if (_disposed) return;
    _lockInternal(reason, clearTabs: clearTabs);
  }

  void _lockInternal(TerminalLockReason reason, {bool clearTabs = false}) {
    _lockGeneration++;
    _grant = null;
    _backgroundTimer?.cancel();
    _backgroundTimer = null;
    for (final tab in _tabs.values) {
      tab.cancelAckTimer();
    }
    if (clearTabs) {
      _tabs.clear();
    }
    state = state.copyWith(
      unlocked: false,
      unlocking: false,
      lockReason: reason,
      ctrlSticky: false,
      tabs: clearTabs ? const [] : List.unmodifiable(_tabs.values),
      activeTerminalId: clearTabs ? null : state.activeTerminalId,
      revision: state.revision + 1,
    );
  }

  // ----------------------------------------------------------------- unlock

  /// Runs `terminal/challenge` -> Keystore biometric `sign` -> `terminal/unlock`.
  ///
  /// Never reuses a cached grant: locked state always demands a fresh user
  /// verification.
  Future<bool> unlock() async {
    if (_disposed || state.unlocking) return false;
    await ensureKeyStatus();
    if (_disposed) return false;
    if (state.keySupported == false) {
      state = state.copyWith(lastError: S.terminalNeedsAndroid11);
      return false;
    }
    if (!_features.enabled) {
      _lockInternal(TerminalLockReason.switchedOff, clearTabs: true);
      return false;
    }
    if (!_features.paired) {
      _lockInternal(TerminalLockReason.notPaired, clearTabs: true);
      return false;
    }
    if (state.hasKey != true) {
      _lockInternal(TerminalLockReason.notPaired);
      return false;
    }

    final gen = _lockGeneration;
    state = state.copyWith(unlocking: true, lastError: null);
    Uint8List? message;
    Uint8List? macBytes;
    try {
      final challenge = await _client.terminalChallenge();
      if (_disposed || gen != _lockGeneration) return false;
      message = terminalUnlockMessage(challenge.nonce);
      macBytes = await _keyPlatform.sign(
        message,
        title: S.terminalPromptTitle,
        subtitle: S.terminalPromptSubtitle,
      );
      if (_disposed || gen != _lockGeneration) return false;
      final mac = encodeTerminalProofMac(macBytes);
      final result = await _client.terminalUnlock(nonce: challenge.nonce, mac: mac);
      if (_disposed || gen != _lockGeneration) return false;
      _grant = result.grant;
      state = state.copyWith(
        unlocked: true,
        unlocking: false,
        lockReason: null,
        lastError: null,
        idleSeconds: result.idleSeconds,
      );
      await _syncAndAttachTabs(gen);
      return !_disposed && gen == _lockGeneration && state.unlocked;
    } on TerminalKeyException catch (e) {
      if (_disposed || gen != _lockGeneration) return false;
      if (e.kind == TerminalKeyErrorKind.invalidated) {
        _lockInternal(TerminalLockReason.keyInvalidated, clearTabs: true);
        state = state.copyWith(hasKey: false, lastError: e.message);
      } else if (e.kind == TerminalKeyErrorKind.unsupported) {
        state = state.copyWith(keySupported: false, unlocking: false, lastError: e.message);
      } else if (e.kind == TerminalKeyErrorKind.cancelled) {
        state = state.copyWith(unlocking: false, lastError: null);
      } else {
        state = state.copyWith(unlocking: false, lastError: e.message);
      }
      return false;
    } on RpcException catch (e) {
      if (_disposed || gen != _lockGeneration) return false;
      _handleRpcError(e);
      return false;
    } on BridgeDisconnectedException {
      if (_disposed || gen != _lockGeneration) return false;
      state = state.copyWith(unlocking: false, lastError: S.errorNotConnected);
      return false;
    } catch (_) {
      if (_disposed || gen != _lockGeneration) return false;
      state = state.copyWith(unlocking: false, lastError: S.terminalKeyError);
      return false;
    } finally {
      if (message != null) message.fillRange(0, message.length, 0);
      if (macBytes != null) macBytes.fillRange(0, macBytes.length, 0);
      if (!_disposed && state.unlocking) {
        state = state.copyWith(unlocking: false);
      }
    }
  }

  // ----------------------------------------------------------------- resume

  Future<void> _resumeAfterReconnect() async {
    if (_disposed || _resuming) return;
    final grant = _grant;
    if (!state.unlocked || grant == null) return;
    final gen = _lockGeneration;
    _resuming = true;
    try {
      final result = await _client.terminalUnlockWithGrant(grant);
      if (_disposed || gen != _lockGeneration) return;
      state = state.copyWith(idleSeconds: result.idleSeconds, lastError: null);
      await _syncAndAttachTabs(gen);
    } on RpcException catch (e) {
      if (_disposed || gen != _lockGeneration) return;
      _handleRpcError(e);
    } on BridgeDisconnectedException {
      // Keep the grant in memory while offline; the next reconnect retries.
    } finally {
      _resuming = false;
    }
  }

  Future<void> _syncAndAttachTabs(int gen) async {
    final summaries = await _client.terminalList();
    if (_disposed || gen != _lockGeneration || !state.unlocked) return;

    final aliveIds = {for (final s in summaries) s.terminalId};
    final staleIds = [
      for (final id in _tabs.keys)
        if (!aliveIds.contains(id)) id,
    ];
    for (final id in staleIds) {
      _tabs.remove(id)?.cancelAckTimer();
    }

    for (final summary in summaries) {
      final existing = _tabs[summary.terminalId];
      if (existing == null) {
        _tabs[summary.terminalId] = TerminalTabState(
          terminalId: summary.terminalId,
          cwd: summary.cwd,
          createdAt: summary.createdAt,
          terminal: _createTerminal(summary.terminalId, cols: 80, rows: 24),
          cols: 80,
          rows: 24,
          exited: summary.isExited,
          exitCode: summary.exitCode,
        );
      } else {
        existing
          ..exited = summary.isExited
          ..exitCode = summary.exitCode;
      }
    }

    final activeId = _tabs.containsKey(state.activeTerminalId)
        ? state.activeTerminalId
        : (_tabs.isEmpty ? null : _tabs.keys.first);
    state = state.copyWith(
      tabs: List.unmodifiable(_tabs.values),
      activeTerminalId: activeId,
      revision: state.revision + 1,
    );

    for (final summary in summaries) {
      if (_disposed || gen != _lockGeneration || !state.unlocked) return;
      final tab = _tabs[summary.terminalId];
      if (tab == null) continue;
      // From 0 for a tab not shown here yet, so the bridge reports what it dropped.
      final fromOffset = tab.hasReceivedOutput ? tab.lastEnd : 0;
      tab
        ..attached = false
        ..cancelAckTimer()
        ..lastAckedOffset = tab.lastEnd;
      final attached = await _client.terminalAttach(
        summary.terminalId,
        fromOffset: fromOffset,
      );
      if (_disposed || gen != _lockGeneration || !state.unlocked) return;
      final target = _tabs[summary.terminalId];
      if (target != null) {
        // Resize emulator silently without echoing a resize RPC; never overwrite
        // lastEnd here because output chunks from fromOffset arrive next.
        _resizeEmulatorSilently(target, attached.cols, attached.rows);
        target.attached = true;
        final cols = target.viewCols;
        final rows = target.viewRows;
        if (cols != null && rows != null) target.terminal.resize(cols, rows);
      }
    }
    if (!_disposed && gen == _lockGeneration) {
      state = state.copyWith(
        tabs: List.unmodifiable(_tabs.values),
        revision: state.revision + 1,
      );
    }
  }

  // ------------------------------------------------------------------- tabs

  Future<TerminalTabState?> openTab(String cwd, {int cols = 80, int rows = 24}) async {
    if (_disposed || !state.unlocked) return null;
    final clampedCols = clampTerminalCols(cols);
    final clampedRows = clampTerminalRows(rows);
    final gen = _lockGeneration;
    try {
      final result = await _client.terminalOpen(
        cwd: cwd,
        cols: clampedCols,
        rows: clampedRows,
      );
      if (_disposed || gen != _lockGeneration) return null;
      final tab = TerminalTabState(
        terminalId: result.terminalId,
        cwd: result.cwd,
        shell: result.shell,
        createdAt: _clock().toUtc(),
        terminal: _createTerminal(result.terminalId, cols: result.cols, rows: result.rows),
        cols: result.cols,
        rows: result.rows,
      )..attached = true;
      _tabs[tab.terminalId] = tab;
      state = state.copyWith(
        tabs: List.unmodifiable(_tabs.values),
        activeTerminalId: tab.terminalId,
        lastError: null,
        revision: state.revision + 1,
      );
      return tab;
    } on RpcException catch (e) {
      if (!_disposed) _handleRpcError(e);
      return null;
    } on BridgeDisconnectedException {
      if (!_disposed) state = state.copyWith(lastError: S.errorNotConnected);
      return null;
    }
  }

  void selectTab(String terminalId) {
    if (!_tabs.containsKey(terminalId) || state.activeTerminalId == terminalId) return;
    state = state.copyWith(activeTerminalId: terminalId, ctrlSticky: false);
  }

  Future<void> closeTab(String terminalId) async {
    if (!_tabs.containsKey(terminalId)) return;
    try {
      await _client.terminalClose(terminalId);
    } on RpcException catch (e) {
      if (e.code == RpcErrorCode.terminalLocked || e.code == RpcErrorCode.featureDisabled) {
        if (!_disposed) _handleRpcError(e);
        return;
      }
      if (e.code != RpcErrorCode.terminalNotFound) {
        if (!_disposed) _handleRpcError(e);
        return;
      }
    } on BridgeDisconnectedException {
      if (!_disposed) state = state.copyWith(lastError: S.errorNotConnected);
      return;
    }
    if (_disposed) return;
    _tabs.remove(terminalId)?.cancelAckTimer();
    final nextActive = state.activeTerminalId == terminalId
        ? (_tabs.isEmpty ? null : _tabs.keys.first)
        : state.activeTerminalId;
    state = state.copyWith(
      tabs: List.unmodifiable(_tabs.values),
      activeTerminalId: nextActive,
      revision: state.revision + 1,
    );
  }

  // ------------------------------------------------------------------ input

  void toggleCtrlSticky() {
    state = state.copyWith(ctrlSticky: !state.ctrlSticky);
  }

  void sendSpecialKey(TerminalKey key) {
    final tab = state.activeTab;
    if (tab == null || !state.unlocked || tab.exited) return;
    final useCtrl = state.ctrlSticky;
    if (useCtrl) state = state.copyWith(ctrlSticky: false);
    tab.terminal.keyInput(key, ctrl: useCtrl);
  }

  void sendCtrlC() {
    final tab = state.activeTab;
    if (tab == null || !state.unlocked || tab.exited) return;
    if (state.ctrlSticky) state = state.copyWith(ctrlSticky: false);
    _sendInputChunks(tab.terminalId, '\u0003');
  }

  void paste(String text) {
    final tab = state.activeTab;
    if (tab == null || !state.unlocked || tab.exited || text.isEmpty) return;
    if (state.ctrlSticky) state = state.copyWith(ctrlSticky: false);
    _bypassOutputTransform = true;
    try {
      tab.terminal.paste(text);
    } finally {
      _bypassOutputTransform = false;
    }
  }

  void sendQuickCommand(TerminalQuickCommand command) {
    final tab = state.activeTab;
    if (tab == null || !state.unlocked || tab.exited) return;
    final payload = command.sendEnter ? '${command.command}\r' : command.command;
    if (payload.isEmpty) return;
    if (state.ctrlSticky) state = state.copyWith(ctrlSticky: false);
    _sendInputChunks(tab.terminalId, payload);
  }

  void _onEmulatorOutput(String terminalId, String data) {
    if (_disposed || !state.unlocked) return;
    final tab = _tabs[terminalId];
    if (tab == null || tab.exited || data.isEmpty) return;
    if (_writingOutput) {
      // The emulator answers a program's query: this must not count as use.
      _sendInputChunks(terminalId, data, auto: true);
      return;
    }
    if (_bypassOutputTransform) {
      _sendInputChunks(terminalId, data);
      return;
    }
    var outgoing = data;
    if (state.ctrlSticky) {
      final ctrlChar = applyStickyCtrl(data);
      state = state.copyWith(ctrlSticky: false);
      if (ctrlChar != null) {
        outgoing = ctrlChar;
      }
    } else if (data == '\n') {
      // Soft keyboards emit LF; ConPTY/PowerShell expect CR for Enter.
      outgoing = '\r';
    }
    _sendInputChunks(terminalId, outgoing);
  }

  void _sendInputChunks(String terminalId, String text, {bool auto = false}) {
    for (final chunk in splitUtf8Chunks(text)) {
      unawaited(
        _client.terminalInput(terminalId, chunk, auto: auto).catchError((Object e) {
          if (_disposed) return;
          if (e is RpcException) {
            _handleRpcError(e);
          } else if (e is BridgeDisconnectedException) {
            state = state.copyWith(lastError: S.errorNotConnected);
          }
        }),
      );
    }
  }

  void _onEmulatorResize(String terminalId, int cols, int rows) {
    if (_disposed || !state.unlocked) return;
    final tab = _tabs[terminalId];
    if (tab == null || tab.exited) return;
    final clampedCols = clampTerminalCols(cols);
    final clampedRows = clampTerminalRows(rows);
    tab
      ..viewCols = clampedCols
      ..viewRows = clampedRows;
    if (tab.cols == clampedCols && tab.rows == clampedRows) return;
    tab
      ..cols = clampedCols
      ..rows = clampedRows;
    if (!_client.isConnected || !tab.attached) return;
    unawaited(
      _client
          .terminalResize(
            terminalId: terminalId,
            cols: clampedCols,
            rows: clampedRows,
          )
          .catchError((Object e) {
            if (!_disposed && e is RpcException) {
              _handleRpcError(e);
            }
          }),
    );
  }

  // ----------------------------------------------------------------- events

  void _onBridgeEvent(BridgeEvent event) {
    if (_disposed) return;
    switch (event) {
      case BridgeConnected(:final result):
        _features = result.features.terminal;
        for (final tab in _tabs.values) {
          tab
            ..attached = false
            ..cancelAckTimer();
        }
        state = state.copyWith(
          idleSeconds: _features.idleSeconds,
          maxTabs: _features.maxTabs,
        );
        if (!_features.enabled) {
          _lockInternal(TerminalLockReason.switchedOff, clearTabs: true);
        } else if (!_features.paired) {
          _lockInternal(TerminalLockReason.notPaired, clearTabs: true);
        } else if (state.unlocked && _grant != null) {
          unawaited(_resumeAfterReconnect());
        }
      case FeaturesChanged(:final features):
        _features = features.terminal;
        state = state.copyWith(
          idleSeconds: _features.idleSeconds,
          maxTabs: _features.maxTabs,
        );
        if (!_features.enabled) {
          _lockInternal(TerminalLockReason.switchedOff, clearTabs: true);
        } else if (!_features.paired) {
          _lockInternal(TerminalLockReason.notPaired, clearTabs: true);
        }
      case TerminalOutputReceived(:final event):
        _onTerminalOutput(event);
      case TerminalExitedReceived(:final event):
        _onTerminalExited(event);
      case TerminalLockedReceived(:final event):
        switch (event.reason) {
          case 'switched_off':
            _lockInternal(TerminalLockReason.switchedOff, clearTabs: true);
          case 'token_rotated':
            _lockInternal(TerminalLockReason.tokenRotated, clearTabs: true);
          default:
            _lockInternal(TerminalLockReason.idle);
        }
      case SessionUpdateReceived():
      case PermissionRequestReceived():
      case PendingPermissionsSynced():
      case BridgeHistoryReset():
      case PresenceChanged():
        break;
    }
  }

  void _onTerminalOutput(TerminalOutputEvent event) {
    if (!state.unlocked) return;
    final tab = _tabs[event.terminalId];
    if (tab == null) return;

    if (event.gap > 0) {
      // Output overflowed the bridge ring: reset the emulator cleanly and show
      // the skipped-output notice before the new contiguous chunk.
      tab.terminal = _createTerminal(tab.terminalId, cols: tab.cols, rows: tab.rows);
      tab.gapBytes = event.gap;
      _writeToEmulator(tab.terminal, '\r\n${S.terminalOutputSkipped}\r\n');
      if (event.data.isNotEmpty) {
        _writeToEmulator(tab.terminal, event.data);
      }
      tab
        ..lastEnd = event.end
        ..hasReceivedOutput = true;
      state = state.copyWith(
        tabs: List.unmodifiable(_tabs.values),
        revision: state.revision + 1,
      );
    } else if (tab.hasReceivedOutput && event.end <= tab.lastEnd) {
      // Already processed this offset range.
      return;
    } else {
      if (event.data.isNotEmpty) {
        _writeToEmulator(tab.terminal, event.data);
      }
      tab
        ..lastEnd = event.end
        ..hasReceivedOutput = true;
    }

    _scheduleAck(tab);
  }

  void _scheduleAck(TerminalTabState tab) {
    final unacked = tab.lastEnd - tab.lastAckedOffset;
    if (unacked <= 0) return;
    if (unacked >= terminalAckBytes) {
      _flushAck(tab);
      return;
    }
    tab.cancelAckTimer();
    tab.ackIdleTimer = Timer(_ackIdleDelay, () {
      if (!_disposed && state.unlocked && identical(_tabs[tab.terminalId], tab)) {
        _flushAck(tab);
      }
    });
  }

  void _flushAck(TerminalTabState tab) {
    tab.cancelAckTimer();
    if (!state.unlocked || !_client.isConnected) return;
    final offset = tab.lastEnd;
    if (offset <= tab.lastAckedOffset) return;
    if (_client.terminalAck(tab.terminalId, offset)) {
      tab.lastAckedOffset = offset;
    }
  }

  void _onTerminalExited(TerminalExitedEvent event) {
    if (event.reason == 'switched_off' || event.reason == 'token_rotated') {
      final tab = _tabs.remove(event.terminalId);
      tab?.cancelAckTimer();
      final nextActive = state.activeTerminalId == event.terminalId
          ? (_tabs.isEmpty ? null : _tabs.keys.first)
          : state.activeTerminalId;
      state = state.copyWith(
        tabs: List.unmodifiable(_tabs.values),
        activeTerminalId: nextActive,
        revision: state.revision + 1,
      );
      return;
    }
    final tab = _tabs[event.terminalId];
    if (tab == null) return;
    tab
      ..exited = true
      ..exitCode = event.exitCode
      ..exitReason = event.reason;
    state = state.copyWith(
      tabs: List.unmodifiable(_tabs.values),
      revision: state.revision + 1,
    );
  }

  // ---------------------------------------------------------------- helpers

  Terminal _createTerminal(String terminalId, {required int cols, required int rows}) {
    final terminal = Terminal(
      maxLines: 1000,
      // Explicitly leave onPrivateOSC / onTitleChange / onIconChange / onBell
      // null so OSC 52 clipboard writes and OSC 8 hyperlinks are ignored.
      onPrivateOSC: null,
      onTitleChange: null,
      onIconChange: null,
      onBell: null,
    );
    terminal.resize(clampTerminalCols(cols), clampTerminalRows(rows));
    terminal.onOutput = (data) => _onEmulatorOutput(terminalId, data);
    terminal.onResize = (w, h, _, _) => _onEmulatorResize(terminalId, w, h);
    return terminal;
  }

  void _resizeEmulatorSilently(TerminalTabState tab, int cols, int rows) {
    final clampedCols = clampTerminalCols(cols);
    final clampedRows = clampTerminalRows(rows);
    final previous = tab.terminal.onResize;
    tab.terminal.onResize = null;
    try {
      tab.terminal.resize(clampedCols, clampedRows);
      tab
        ..cols = clampedCols
        ..rows = clampedRows;
    } finally {
      tab.terminal.onResize = previous;
    }
  }

  void _writeToEmulator(Terminal terminal, String data) {
    _writingOutput = true;
    try {
      terminal.write(data);
    } finally {
      _writingOutput = false;
    }
  }

  void _handleRpcError(RpcException error) {
    final reason = rpcDataReason(error);
    if (error.code == RpcErrorCode.featureDisabled) {
      switch (reason) {
        case 'insecure_transport':
          _lockInternal(TerminalLockReason.insecureTransport, clearTabs: true);
        case 'elevated':
          _lockInternal(TerminalLockReason.elevated, clearTabs: true);
        default:
          _lockInternal(TerminalLockReason.switchedOff, clearTabs: true);
      }
      state = state.copyWith(lastError: _rpcMessage(error));
      return;
    }
    if (error.code == RpcErrorCode.terminalLocked) {
      final lockReason = switch (reason) {
        'idle' => TerminalLockReason.idle,
        'not_paired' => TerminalLockReason.notPaired,
        'too_many_attempts' => TerminalLockReason.tooManyAttempts,
        'bad_proof' => TerminalLockReason.badProof,
        _ => TerminalLockReason.unlockRequired,
      };
      _lockInternal(lockReason, clearTabs: lockReason == TerminalLockReason.notPaired);
      state = state.copyWith(lastError: _rpcMessage(error));
      return;
    }
    state = state.copyWith(lastError: _rpcMessage(error));
  }

  String _rpcMessage(RpcException error) {
    final reason = rpcDataReason(error);
    if (error.code == RpcErrorCode.featureDisabled) {
      return switch (reason) {
        'insecure_transport' => S.errorFeatureInsecure,
        'elevated' => S.errorFeatureElevated,
        _ => S.terminalFeatureOffTitle,
      };
    }
    if (error.code == RpcErrorCode.terminalLocked) {
      return switch (reason) {
        'idle' => S.terminalLockIdle,
        'not_paired' => S.terminalNotPairedBody,
        'too_many_attempts' => S.terminalLockTooManyAttempts,
        'bad_proof' => S.terminalLockBadProof,
        _ => S.terminalLockUnlockRequired,
      };
    }
    if (error.code == RpcErrorCode.terminalFailed) {
      return switch (reason) {
        'max_tabs' => S.terminalErrorMaxTabs,
        'input_full' => S.terminalErrorInputFull,
        _ => S.terminalErrorStart,
      };
    }
    if (error.code == RpcErrorCode.terminalNotFound) {
      return S.terminalErrorNotFound;
    }
    return error.message.isNotEmpty ? error.message : S.errorGeneric('${error.code}');
  }
}
