import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('AndroidManifest exports neither the foreground service nor the action receiver', () {
    final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
    expect(
      RegExp(r'<service[^>]*android:name="\.KumandaForegroundService"[^>]*android:exported="false"').hasMatch(manifest),
      isTrue,
    );
    expect(
      RegExp(r'<receiver[^>]*android:name="\.NotificationActionReceiver"[^>]*android:exported="false"').hasMatch(manifest),
      isTrue,
    );
  });

  test('NotificationHelper enforces FLAG_IMMUTABLE, lockscreen privacy, unlock auth and URI binding', () {
    final helper = File('android/app/src/main/kotlin/io/github/erenbezgin/kumanda/NotificationHelper.kt')
        .readAsStringSync();
    final pendingCalls = RegExp(r'PendingIntent\.get(?:Activity|Broadcast)\([\s\S]*?\)\s*,?\s*\n').allMatches(helper);
    expect(pendingCalls.length, 6);
    for (final call in pendingCalls) {
      expect(call.group(0), contains('PendingIntent.FLAG_IMMUTABLE'));
    }
    expect(helper, contains('Notification.VISIBILITY_PRIVATE'));
    expect(helper, contains('.setPublicVersion('));
    expect(helper, contains('.setAuthenticationRequired(true)'));
    expect(helper, contains('kumanda://approval/'));
  });

  test('NotificationActionReceiver refuses approve action while device is locked', () {
    final receiver = File('android/app/src/main/kotlin/io/github/erenbezgin/kumanda/NotificationActionReceiver.kt')
        .readAsStringSync();
    expect(receiver, contains('KeyguardManager'));
    expect(receiver, contains('isKeyguardLocked'));
  });

  test('notification and service sources do not log secrets or commands', () {
    final files = [
      'android/app/src/main/kotlin/io/github/erenbezgin/kumanda/KumandaForegroundService.kt',
      'android/app/src/main/kotlin/io/github/erenbezgin/kumanda/MainActivity.kt',
      'android/app/src/main/kotlin/io/github/erenbezgin/kumanda/NotificationActionReceiver.kt',
      'android/app/src/main/kotlin/io/github/erenbezgin/kumanda/NotificationBridge.kt',
      'android/app/src/main/kotlin/io/github/erenbezgin/kumanda/NotificationHelper.kt',
      'lib/notifications/approval_safety.dart',
      'lib/notifications/notification_controller.dart',
      'lib/notifications/notification_format.dart',
      'lib/notifications/notification_platform.dart',
    ];
    final forbiddenLog = RegExp(r'\b(?:Log\.(?:v|d|i|w|e)|println|print|debugPrint)\s*\(');
    for (final path in files) {
      final text = File(path).readAsStringSync();
      expect(forbiddenLog.hasMatch(text), isFalse, reason: path);
    }
  });
}
