/// Coordinates Android foreground service lifetime, approval & turn
/// notifications, notification action responses and tap navigation.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/bridge_client.dart';
import '../protocol/models.dart';
import '../protocol/pairing.dart';
import '../state/bridge_store.dart';
import '../state/notification_settings.dart';
import '../state/providers.dart';
import 'approval_safety.dart';
import 'notification_format.dart';
import 'notification_platform.dart';

typedef TimerFactory = Timer Function(Duration duration, void Function() callback);

class NotificationController {
  NotificationController(
    this._ref, {
    DateTime Function()? now,
    this._presenceDelay = defaultPresenceDelay,
    TimerFactory? createTimer,
  }) : _platform = _ref.read(notificationPlatformProvider),
       _client = _ref.read(bridgeClientProvider),
       _now = now ?? DateTime.now,
       _createTimer = createTimer ?? Timer.new {
    // Ensure BridgeStore subscribes to client.events before we process notifications.
    _ref.read(bridgeStoreProvider);

    _subscriptions.addAll([
      _client.events.listen(_onBridgeEvent),
      _platform.actions.listen(_onNotificationAction),
      _platform.taps.listen(_onNotificationTap),
      _platform.serviceStopped.listen((_) => _onServiceStopped()),
    ]);

    _ref.listen<AsyncValue<Pairing?>>(pairingProvider, (_, next) {
      if (next.hasValue && next.value == null) {
        _stoppedByUser = false;
        _clearTracking();
        unawaited(_platform.cancelAllTransient());
      }
      _syncService();
    }, fireImmediately: true);

    _ref.listen<AsyncValue<NotificationSettings>>(notificationSettingsProvider, (_, next) {
      if (next.hasValue && next.value!.enabled) {
        _stoppedByUser = false;
      } else if (next.hasValue && !next.value!.enabled) {
        _clearTracking();
        unawaited(_platform.cancelAllTransient());
      }
      _syncService();
    }, fireImmediately: true);

    _ref.listen<BridgeStatus>(bridgeStatusProvider, (_, _) => _syncService(), fireImmediately: true);

    _ref.listen<bool>(bridgeStoreProvider.select((s) => s.atPc), (previous, next) {
      if (previous == true && !next) {
        _flushPendingNotifications();
      }
    });
  }

  static const defaultPresenceDelay = Duration(seconds: 20);

  final Ref _ref;
  final NotificationPlatform _platform;
  final BridgeClient _client;
  final DateTime Function() _now;
  final Duration _presenceDelay;
  final TimerFactory _createTimer;

  final List<StreamSubscription<dynamic>> _subscriptions = [];
  final _navigationTargets = StreamController<NotificationTapTarget>.broadcast();

  final Set<String> _notifiedPermissions = {};
  final Set<String> _activeApprovalNotifications = {};
  final Map<String, ({PermissionRequest request, Timer timer})> _pendingApprovals = {};
  final Map<int, ({String sessionId, String title, String body, Timer timer})> _pendingTurns = {};

  bool _inForeground = true;
  String? _activeSessionId;
  bool _stoppedByUser = false;
  bool _serviceRunning = false;
  String? _lastServiceTitle;
  String? _lastServiceBody;
  bool _disposed = false;

  Stream<NotificationTapTarget> get navigationTargets => _navigationTargets.stream;

  Future<NotificationTapTarget?> takeInitialLaunchTarget() => _platform.takeInitialLaunchTarget();

  NotificationSettings get _settings =>
      _ref.read(notificationSettingsProvider).value ?? const NotificationSettings();

  void setForeground(bool inForeground) {
    if (_inForeground == inForeground) return;
    _inForeground = inForeground;
    if (inForeground && _stoppedByUser) {
      _stoppedByUser = false;
      final pairing = _ref.read(pairingProvider).value;
      if (pairing != null) {
        _client.connect(pairing);
        _client.retryNow();
      }
      _syncService();
    }
  }

  void setActiveSession(String? sessionId) {
    _activeSessionId = sessionId;
  }

  Future<void> cancelApproval(String permissionId) {
    _pendingApprovals.remove(permissionId)?.timer.cancel();
    _activeApprovalNotifications.remove(permissionId);
    return _platform.cancelApproval(permissionId);
  }

  void _clearPendingTimers() {
    for (final entry in _pendingApprovals.values) {
      entry.timer.cancel();
    }
    _pendingApprovals.clear();
    for (final entry in _pendingTurns.values) {
      entry.timer.cancel();
    }
    _pendingTurns.clear();
  }

  void _clearTracking() {
    _clearPendingTimers();
    _notifiedPermissions.clear();
    _activeApprovalNotifications.clear();
  }

  bool get _atPc => _ref.read(bridgeStoreProvider).atPc;

  void _flushPendingNotifications() {
    if (_disposed || !_notificationsActive) {
      _clearPendingTimers();
      return;
    }
    final pendingApprovals = _pendingApprovals.values.toList();
    _pendingApprovals.clear();
    for (final entry in pendingApprovals) {
      entry.timer.cancel();
      _showApprovalIfPending(entry.request);
    }

    final pendingTurns = _pendingTurns.values.toList();
    _pendingTurns.clear();
    for (final entry in pendingTurns) {
      entry.timer.cancel();
      if (_settings.turnNotifications && !_isViewingSession(entry.sessionId)) {
        unawaited(
          _platform.showTurn(
            sessionId: entry.sessionId,
            title: entry.title,
            body: entry.body,
            publicText: S.notifLockscreenTurn,
          ),
        );
      }
    }
  }

  void _showApprovalIfPending(PermissionRequest request) {
    if (_disposed || !_notificationsActive) return;
    if (_notifiedPermissions.contains(request.permissionId)) return;
    if (_isViewingSession(request.sessionId)) return;
    final approval = _ref.read(bridgeStoreProvider).approvals[request.permissionId];
    if (approval == null || approval.sent != null) return;

    _notifiedPermissions.add(request.permissionId);
    _activeApprovalNotifications.add(request.permissionId);
    final ctx = _sessionContext(request.sessionId, agentId: request.agentId);
    final formatted = formatApprovalNotification(request, agentTitle: ctx.agentTitle, cwd: ctx.cwd);
    final allowQuickApprove = isQuickApproveAllowed(request, cwd: ctx.cwd);
    unawaited(
      _platform.showApproval(
        permissionId: request.permissionId,
        sessionId: request.sessionId,
        title: formatted.title,
        body: formatted.body,
        approveLabel: S.approve,
        denyLabel: S.deny,
        reviewLabel: S.notifReviewInApp,
        allowQuickApprove: allowQuickApprove,
        publicText: S.notifLockscreenApproval,
      ),
    );
  }

  bool get _notificationsActive {
    final pairing = _ref.read(pairingProvider).value;
    return pairing != null && _settings.enabled && !_stoppedByUser;
  }

  void _syncService() {
    if (_disposed) return;
    if (!_notificationsActive) {
      if (_serviceRunning) {
        _serviceRunning = false;
        _lastServiceTitle = null;
        _lastServiceBody = null;
        unawaited(_platform.stopService());
      }
      return;
    }

    final status = _ref.read(bridgeStatusProvider);
    final (String title, String body) = switch (status.phase) {
      BridgePhase.connected => (
        S.notifServiceConnected,
        status.address?.label ?? S.notifServiceListening,
      ),
      BridgePhase.authFailed => (S.notifServiceDisconnected, S.notifServiceAuthFailed),
      BridgePhase.idle || BridgePhase.connecting || BridgePhase.waiting => (
        S.notifServiceDisconnected,
        S.notifServiceReconnecting,
      ),
    };

    if (_serviceRunning && _lastServiceTitle == title && _lastServiceBody == body) return;
    _serviceRunning = true;
    _lastServiceTitle = title;
    _lastServiceBody = body;
    unawaited(_platform.startOrUpdateService(title: title, body: body, stopLabel: S.notifStop));
  }

  ({String agentTitle, String cwd}) _sessionContext(String sessionId, {String? agentId}) {
    final storeState = _ref.read(bridgeStoreProvider);
    final session = storeState.sessions[sessionId];
    final resolvedAgent = agentId ?? session?.agent ?? 'claude';
    final agentTitle = storeState.agent(resolvedAgent)?.title ?? S.agentName(resolvedAgent);
    return (agentTitle: agentTitle, cwd: session?.cwd ?? '');
  }

  bool _isViewingSession(String sessionId) => _inForeground && _activeSessionId == sessionId;

  void _onBridgeEvent(BridgeEvent event) {
    if (_disposed) return;
    switch (event) {
      case BridgeConnected():
      case FeaturesChanged():
      case PresenceChanged():
      case TerminalOutputReceived():
      case TerminalExitedReceived():
      case TerminalLockedReceived():
        break;
      case PermissionRequestReceived(:final request):
        if (!_notificationsActive) return;
        if (_notifiedPermissions.contains(request.permissionId)) return;
        if (_pendingApprovals.containsKey(request.permissionId)) return;
        if (_isViewingSession(request.sessionId)) return;

        if (_atPc) {
          final permissionId = request.permissionId;
          final timer = _createTimer(_presenceDelay, () {
            final entry = _pendingApprovals.remove(permissionId);
            if (entry != null) _showApprovalIfPending(entry.request);
          });
          _pendingApprovals[permissionId] = (request: request, timer: timer);
          return;
        }
        _showApprovalIfPending(request);
      case SessionUpdateReceived(:final notification, :final replayed):
        final update = notification.update;
        if (update is PermissionResolved) {
          _pendingApprovals.remove(update.permissionId)?.timer.cancel();
          _activeApprovalNotifications.remove(update.permissionId);
          _notifiedPermissions.remove(update.permissionId);
          unawaited(_platform.cancelApproval(update.permissionId));
          return;
        }
        if (replayed || !_notificationsActive || !_settings.turnNotifications) return;
        if (_isViewingSession(notification.sessionId)) return;

        if (update is TurnEnded && update.status != TurnStatus.cancelledByUser) {
          final ctx = _sessionContext(notification.sessionId);
          final formatted = formatTurnNotification(update, agentTitle: ctx.agentTitle, cwd: ctx.cwd);
          if (_atPc) {
            final seq = notification.seq;
            _pendingTurns.remove(seq)?.timer.cancel();
            final timer = _createTimer(_presenceDelay, () {
              final entry = _pendingTurns.remove(seq);
              if (entry == null || _disposed || _atPc) return;
              if (!_notificationsActive || !_settings.turnNotifications) return;
              if (_isViewingSession(entry.sessionId)) return;
              unawaited(
                _platform.showTurn(
                  sessionId: entry.sessionId,
                  title: entry.title,
                  body: entry.body,
                  publicText: S.notifLockscreenTurn,
                ),
              );
            });
            _pendingTurns[seq] = (
              sessionId: notification.sessionId,
              title: formatted.title,
              body: formatted.body,
              timer: timer,
            );
            return;
          }
          unawaited(
            _platform.showTurn(
              sessionId: notification.sessionId,
              title: formatted.title,
              body: formatted.body,
              publicText: S.notifLockscreenTurn,
            ),
          );
        } else if (update is AgentError) {
          final ctx = _sessionContext(notification.sessionId);
          final formatted = formatAgentErrorNotification(update, agentTitle: ctx.agentTitle, cwd: ctx.cwd);
          unawaited(
            _platform.showTurn(
              sessionId: notification.sessionId,
              title: formatted.title,
              body: formatted.body,
              publicText: S.notifLockscreenTurn,
            ),
          );
        } else if (update is VerificationUpdate &&
            (update.state == VerificationState.failed ||
                update.state == VerificationState.timeout ||
                update.state == VerificationState.error)) {
          final ctx = _sessionContext(notification.sessionId);
          final formatted = formatVerificationNotification(update, agentTitle: ctx.agentTitle, cwd: ctx.cwd);
          unawaited(
            _platform.showTurn(
              sessionId: notification.sessionId,
              title: formatted.title,
              body: formatted.body,
              publicText: S.notifLockscreenVerification,
            ),
          );
        }
      case PendingPermissionsSynced(:final pendingIds):
        final stalePending = [
          for (final id in _pendingApprovals.keys)
            if (!pendingIds.contains(id)) id,
        ];
        for (final id in stalePending) {
          _pendingApprovals.remove(id)?.timer.cancel();
        }
        final stale = [
          for (final id in _activeApprovalNotifications)
            if (!pendingIds.contains(id)) id,
        ];
        for (final id in stale) {
          _activeApprovalNotifications.remove(id);
          _notifiedPermissions.remove(id);
          unawaited(_platform.cancelApproval(id));
        }
      case BridgeHistoryReset():
        _clearTracking();
        unawaited(_platform.cancelAllTransient());
    }
  }

  void _onNotificationAction(NotificationActionEvent action) {
    if (_disposed) return;
    _activeApprovalNotifications.remove(action.permissionId);
    unawaited(_platform.cancelApproval(action.permissionId));
    final storeState = _ref.read(bridgeStoreProvider);
    final approval = storeState.approvals[action.permissionId];
    if (approval == null) return;
    if (approval.request.sessionId != action.sessionId) return;
    if (approval.sent != null) return;
    final expiresAt = approval.request.expiresAt;
    if (expiresAt != null && !expiresAt.isAfter(_now().toUtc())) return;
    if (action.decision == PermissionDecision.allow) {
      final cwd = storeState.sessions[approval.request.sessionId]?.cwd ?? '';
      if (!isQuickApproveAllowed(approval.request, cwd: cwd)) return;
    }
    _ref.read(bridgeStoreProvider.notifier).answer(approval, action.decision);
  }

  void _onNotificationTap(NotificationTapTarget target) {
    if (!_disposed) _navigationTargets.add(target);
  }

  void _onServiceStopped() {
    if (_disposed) return;
    _stoppedByUser = true;
    _serviceRunning = false;
    _lastServiceTitle = null;
    _lastServiceBody = null;
    if (!_inForeground) {
      unawaited(_client.disconnect());
    }
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _clearPendingTimers();
    for (final subscription in _subscriptions) {
      unawaited(subscription.cancel());
    }
    _subscriptions.clear();
    unawaited(_navigationTargets.close());
  }
}
