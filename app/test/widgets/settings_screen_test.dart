import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/notifications/notification_platform.dart';
import 'package:kumanda/state/app_settings.dart';
import 'package:kumanda/state/notification_settings.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/ui/settings_screen.dart';

import '../support/fake_notification_platform.dart';

void main() {
  final look = MemoryAppSettingsStorage();
  setUp(() => look.value = null);

  Widget wrap(FakeNotificationPlatform platform, MemoryNotificationSettingsStorage storage, {Key? key}) {
    return ProviderScope(
      key: key,
      overrides: [
        notificationPlatformProvider.overrideWithValue(platform),
        notificationSettingsStorageProvider.overrideWithValue(storage),
        appSettingsStorageProvider.overrideWithValue(look),
      ],
      child: const MaterialApp(home: SettingsScreen()),
    );
  }

  testWidgets('toggles master and turn switches and persists settings', (tester) async {
    final platform = FakeNotificationPlatform();
    addTearDown(platform.dispose);
    final storage = MemoryNotificationSettingsStorage();

    await tester.pumpWidget(wrap(platform, storage));
    await tester.pumpAndSettle();

    expect(find.text(S.settingsTitle), findsOneWidget);
    expect(find.text(S.notificationsEnabledTitle), findsOneWidget);
    expect(find.text(S.turnNotificationsTitle), findsOneWidget);

    var switches = tester.widgetList<SwitchListTile>(find.byType(SwitchListTile)).toList();
    expect(switches[0].value, isTrue);
    expect(switches[1].value, isTrue);
    expect(switches[1].onChanged, isNotNull);

    // Disable turn notifications first.
    await tester.tap(find.text(S.turnNotificationsTitle));
    await tester.pumpAndSettle();
    expect(jsonDecode(storage.value!), {'enabled': true, 'turnNotifications': false});

    // Disable master switch: turn switch becomes disabled (onChanged == null).
    await tester.tap(find.text(S.notificationsEnabledTitle));
    await tester.pumpAndSettle();
    expect(jsonDecode(storage.value!), {'enabled': false, 'turnNotifications': false});

    switches = tester.widgetList<SwitchListTile>(find.byType(SwitchListTile)).toList();
    expect(switches[0].value, isFalse);
    expect(switches[1].onChanged, isNull);
  });

  testWidgets('Android 13+ permission request and settings fallback', (tester) async {
    final platform = FakeNotificationPlatform()
      ..permissionStatus = const NotificationPermissionStatus(
        notificationsGranted: false,
        needsNotificationPermission: true,
        ignoringBatteryOptimizations: false,
      )
      ..requestPermissionResult = false;
    addTearDown(platform.dispose);

    await tester.pumpWidget(wrap(platform, MemoryNotificationSettingsStorage()));
    await tester.pumpAndSettle();

    expect(find.text(S.notificationPermissionMissing), findsOneWidget);
    expect(find.text(S.openSystemSettings), findsNothing);

    // First ask returns false: shows system settings fallback button.
    await tester.tap(find.text(S.requestPermission));
    await tester.pumpAndSettle();
    expect(platform.requestPermissionCalls, 1);
    expect(find.text(S.openSystemSettings), findsOneWidget);

    await tester.tap(find.text(S.openSystemSettings));
    await tester.pumpAndSettle();
    expect(platform.openNotificationSettingsCalls, 1);

    // Next ask grants permission: status updates to granted.
    platform.requestPermissionResult = true;
    await tester.tap(find.text(S.requestPermission));
    await tester.pumpAndSettle();
    expect(platform.requestPermissionCalls, 2);
    expect(find.text(S.notificationPermissionGranted), findsOneWidget);
    expect(find.text(S.requestPermission), findsNothing);
  });

  testWidgets('battery optimization tile reflects status and opens Android settings', (tester) async {
    final platform = FakeNotificationPlatform()
      ..permissionStatus = const NotificationPermissionStatus(
        notificationsGranted: true,
        needsNotificationPermission: true,
        ignoringBatteryOptimizations: false,
      );
    addTearDown(platform.dispose);

    await tester.pumpWidget(wrap(platform, MemoryNotificationSettingsStorage()));
    await tester.pumpAndSettle();

    expect(find.text(S.batteryOptimizationRestricted), findsOneWidget);
    await tester.tap(find.text(S.openBatterySettings));
    await tester.pumpAndSettle();
    expect(platform.requestBatteryCalls, 1);

    // When exempt: shows exempt message and no action button.
    final platformExempt = FakeNotificationPlatform()
      ..permissionStatus = const NotificationPermissionStatus(
        notificationsGranted: true,
        needsNotificationPermission: false,
        ignoringBatteryOptimizations: true,
      );
    addTearDown(platformExempt.dispose);

    await tester.pumpWidget(wrap(platformExempt, MemoryNotificationSettingsStorage(), key: UniqueKey()));
    await tester.pumpAndSettle();

    expect(find.text(S.batteryOptimizationExempt), findsOneWidget);
    expect(find.text(S.openBatterySettings), findsNothing);
  });

  testWidgets('the theme choice is applied and remembered', (tester) async {
    final platform = FakeNotificationPlatform();
    addTearDown(platform.dispose);
    await tester.pumpWidget(wrap(platform, MemoryNotificationSettingsStorage()));
    await tester.pumpAndSettle();

    await tester.tap(find.text(S.themeLight));
    await tester.pumpAndSettle();
    expect(jsonDecode(look.value!), {'theme': 'light', 'guideSeen': false});
    expect(tester.widget<SegmentedButton<ThemeMode>>(find.byType(SegmentedButton<ThemeMode>)).selected, {
      ThemeMode.light,
    });
  });
}
