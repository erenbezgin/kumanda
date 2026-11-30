/// Scriptable [NotificationPlatform] for controller and widget tests.
library;

import 'dart:async';

import 'package:kumanda/notifications/notification_platform.dart';
import 'package:kumanda/protocol/models.dart';

class FakeNotificationPlatform implements NotificationPlatform {
  final _actions = StreamController<NotificationActionEvent>.broadcast();
  final _taps = StreamController<NotificationTapTarget>.broadcast();
  final _serviceStopped = StreamController<void>.broadcast();

  final List<({String title, String body, String stopLabel})> serviceUpdates = [];
  int stopCount = 0;

  final List<
    ({
      String permissionId,
      String sessionId,
      String title,
      String body,
      String approveLabel,
      String denyLabel,
      String reviewLabel,
      bool allowQuickApprove,
      String publicText,
    })
  >
  shownApprovals = [];
  final List<String> cancelledApprovals = [];

  final List<({String sessionId, String title, String body, String publicText})> shownTurns = [];
  int cancelAllTransientCount = 0;

  NotificationTapTarget? initialLaunchTarget;
  NotificationPermissionStatus permissionStatus = const NotificationPermissionStatus(
    notificationsGranted: false,
    needsNotificationPermission: true,
    ignoringBatteryOptimizations: false,
  );
  bool requestPermissionResult = true;
  int requestPermissionCalls = 0;
  int openNotificationSettingsCalls = 0;
  int requestBatteryCalls = 0;

  @override
  Stream<NotificationActionEvent> get actions => _actions.stream;

  @override
  Stream<NotificationTapTarget> get taps => _taps.stream;

  @override
  Stream<void> get serviceStopped => _serviceStopped.stream;

  void emitAction(String permissionId, String sessionId, PermissionDecision decision) {
    _actions.add(NotificationActionEvent(permissionId: permissionId, sessionId: sessionId, decision: decision));
  }

  void emitTap(String sessionId, {String? permissionId}) {
    _taps.add(NotificationTapTarget(sessionId: sessionId, permissionId: permissionId));
  }

  void emitServiceStopped() => _serviceStopped.add(null);

  @override
  Future<void> startOrUpdateService({required String title, required String body, required String stopLabel}) async {
    serviceUpdates.add((title: title, body: body, stopLabel: stopLabel));
  }

  @override
  Future<void> stopService() async {
    stopCount++;
  }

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
  }) async {
    shownApprovals.add((
      permissionId: permissionId,
      sessionId: sessionId,
      title: title,
      body: body,
      approveLabel: approveLabel,
      denyLabel: denyLabel,
      reviewLabel: reviewLabel,
      allowQuickApprove: allowQuickApprove,
      publicText: publicText,
    ));
  }

  @override
  Future<void> cancelApproval(String permissionId) async {
    cancelledApprovals.add(permissionId);
  }

  @override
  Future<void> showTurn({
    required String sessionId,
    required String title,
    required String body,
    required String publicText,
  }) async {
    shownTurns.add((sessionId: sessionId, title: title, body: body, publicText: publicText));
  }

  @override
  Future<void> cancelAllTransient() async {
    cancelAllTransientCount++;
  }

  @override
  Future<NotificationTapTarget?> takeInitialLaunchTarget() async {
    final target = initialLaunchTarget;
    initialLaunchTarget = null;
    return target;
  }

  @override
  Future<NotificationPermissionStatus> getPermissionStatus() async => permissionStatus;

  @override
  Future<bool> requestNotificationPermission() async {
    requestPermissionCalls++;
    permissionStatus = NotificationPermissionStatus(
      notificationsGranted: requestPermissionResult,
      needsNotificationPermission: permissionStatus.needsNotificationPermission,
      ignoringBatteryOptimizations: permissionStatus.ignoringBatteryOptimizations,
    );
    return requestPermissionResult;
  }

  @override
  Future<void> openNotificationSettings() async {
    openNotificationSettingsCalls++;
  }

  @override
  Future<void> requestIgnoreBatteryOptimizations() async {
    requestBatteryCalls++;
  }

  @override
  void dispose() {
    unawaited(_actions.close());
    unawaited(_taps.close());
    unawaited(_serviceStopped.close());
  }
}
