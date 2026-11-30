/// Platform interface and Android MethodChannel implementation for notifications
/// and the foreground service.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../protocol/models.dart';

class NotificationPermissionStatus {
  const NotificationPermissionStatus({
    required this.notificationsGranted,
    required this.needsNotificationPermission,
    required this.ignoringBatteryOptimizations,
  });

  static const unknown = NotificationPermissionStatus(
    notificationsGranted: true,
    needsNotificationPermission: false,
    ignoringBatteryOptimizations: true,
  );

  final bool notificationsGranted;
  final bool needsNotificationPermission;
  final bool ignoringBatteryOptimizations;

  @override
  bool operator ==(Object other) =>
      other is NotificationPermissionStatus &&
      other.notificationsGranted == notificationsGranted &&
      other.needsNotificationPermission == needsNotificationPermission &&
      other.ignoringBatteryOptimizations == ignoringBatteryOptimizations;

  @override
  int get hashCode => Object.hash(notificationsGranted, needsNotificationPermission, ignoringBatteryOptimizations);
}

class NotificationActionEvent {
  const NotificationActionEvent({
    required this.permissionId,
    required this.sessionId,
    required this.decision,
  });

  final String permissionId;
  final String sessionId;
  final PermissionDecision decision;
}

class NotificationTapTarget {
  const NotificationTapTarget({required this.sessionId, this.permissionId});

  final String sessionId;
  final String? permissionId;

  @override
  bool operator ==(Object other) =>
      other is NotificationTapTarget && other.sessionId == sessionId && other.permissionId == permissionId;

  @override
  int get hashCode => Object.hash(sessionId, permissionId);
}

abstract interface class NotificationPlatform {
  Stream<NotificationActionEvent> get actions;
  Stream<NotificationTapTarget> get taps;
  Stream<void> get serviceStopped;

  Future<void> startOrUpdateService({required String title, required String body, required String stopLabel});
  Future<void> stopService();

  Future<void> showApproval({
    required String permissionId,
    required String sessionId,
    required String title,
    required String body,
    required String approveLabel,
    required String denyLabel,
    required String reviewLabel,
    required bool allowQuickApprove,
    required String publicText,
  });
  Future<void> cancelApproval(String permissionId);

  Future<void> showTurn({
    required String sessionId,
    required String title,
    required String body,
    required String publicText,
  });
  Future<void> cancelAllTransient();

  Future<NotificationTapTarget?> takeInitialLaunchTarget();
  Future<NotificationPermissionStatus> getPermissionStatus();
  Future<bool> requestNotificationPermission();
  Future<void> openNotificationSettings();
  Future<void> requestIgnoreBatteryOptimizations();

  void dispose();
}

class MethodChannelNotificationPlatform implements NotificationPlatform {
  MethodChannelNotificationPlatform() {
    if (_isAndroid) {
      _channel.setMethodCallHandler(_handleCall);
    }
  }

  static const _channel = MethodChannel('io.github.erenbezgin.kumanda/notifications');

  bool get _isAndroid => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  final _actions = StreamController<NotificationActionEvent>.broadcast();
  final _taps = StreamController<NotificationTapTarget>.broadcast();
  final _serviceStopped = StreamController<void>.broadcast();
  bool _disposed = false;

  @override
  Stream<NotificationActionEvent> get actions => _actions.stream;

  @override
  Stream<NotificationTapTarget> get taps => _taps.stream;

  @override
  Stream<void> get serviceStopped => _serviceStopped.stream;

  Future<dynamic> _handleCall(MethodCall call) async {
    if (_disposed) return;
    switch (call.method) {
      case 'onNotificationAction':
        final args = call.arguments;
        if (args is Map) {
          final permissionId = args['permissionId'];
          final sessionId = args['sessionId'];
          final decisionRaw = args['decision'];
          final decision = decisionRaw is String ? PermissionDecision.fromOptionId(decisionRaw) : null;
          if (permissionId is String && sessionId is String && decision != null) {
            _actions.add(NotificationActionEvent(
              permissionId: permissionId,
              sessionId: sessionId,
              decision: decision,
            ));
          }
        }
      case 'onNotificationTap':
        final args = call.arguments;
        if (args is Map && args['sessionId'] is String) {
          _taps.add(NotificationTapTarget(
            sessionId: args['sessionId'] as String,
            permissionId: args['permissionId'] as String?,
          ));
        }
      case 'onServiceStopped':
        _serviceStopped.add(null);
    }
  }

  Future<T?> _invoke<T>(String method, [Object? arguments]) async {
    if (!_isAndroid || _disposed) return null;
    try {
      return await _channel.invokeMethod<T>(method, arguments);
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<void> startOrUpdateService({required String title, required String body, required String stopLabel}) =>
      _invoke<void>('startService', {'title': title, 'body': body, 'stopLabel': stopLabel});

  @override
  Future<void> stopService() => _invoke<void>('stopService');

  @override
  Future<void> showApproval({
    required String permissionId,
    required String sessionId,
    required String title,
    required String body,
    required String approveLabel,
    required String denyLabel,
    required String reviewLabel,
    required bool allowQuickApprove,
    required String publicText,
  }) => _invoke<void>('showApproval', {
    'permissionId': permissionId,
    'sessionId': sessionId,
    'title': title,
    'body': body,
    'approveLabel': approveLabel,
    'denyLabel': denyLabel,
    'reviewLabel': reviewLabel,
    'allowQuickApprove': allowQuickApprove,
    'publicText': publicText,
  });

  @override
  Future<void> cancelApproval(String permissionId) => _invoke<void>('cancelApproval', {'permissionId': permissionId});

  @override
  Future<void> showTurn({
    required String sessionId,
    required String title,
    required String body,
    required String publicText,
  }) => _invoke<void>('showTurn', {'sessionId': sessionId, 'title': title, 'body': body, 'publicText': publicText});

  @override
  Future<void> cancelAllTransient() => _invoke<void>('cancelAllTransient');

  @override
  Future<NotificationTapTarget?> takeInitialLaunchTarget() async {
    final result = await _invoke<Map<Object?, Object?>>('takeInitialLaunchTarget');
    if (result == null) return null;
    final sessionId = result['sessionId'];
    if (sessionId is! String || sessionId.isEmpty) return null;
    final permissionId = result['permissionId'];
    return NotificationTapTarget(
      sessionId: sessionId,
      permissionId: permissionId is String && permissionId.isNotEmpty ? permissionId : null,
    );
  }

  @override
  Future<NotificationPermissionStatus> getPermissionStatus() async {
    final result = await _invoke<Map<Object?, Object?>>('getPermissionStatus');
    if (result == null) return NotificationPermissionStatus.unknown;
    return NotificationPermissionStatus(
      notificationsGranted: result['notificationsGranted'] as bool? ?? true,
      needsNotificationPermission: result['needsNotificationPermission'] as bool? ?? false,
      ignoringBatteryOptimizations: result['ignoringBatteryOptimizations'] as bool? ?? true,
    );
  }

  @override
  Future<bool> requestNotificationPermission() async =>
      (await _invoke<bool>('requestNotificationPermission')) ?? true;

  @override
  Future<void> openNotificationSettings() => _invoke<void>('openNotificationSettings');

  @override
  Future<void> requestIgnoreBatteryOptimizations() => _invoke<void>('requestIgnoreBatteryOptimizations');

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    if (_isAndroid) {
      _channel.setMethodCallHandler(null);
    }
    unawaited(_actions.close());
    unawaited(_taps.close());
    unawaited(_serviceStopped.close());
  }
}
