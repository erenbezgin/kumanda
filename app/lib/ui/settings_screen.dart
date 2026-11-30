/// Notification and Android system permission settings.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../notifications/notification_platform.dart';
import '../state/notification_settings.dart';
import '../state/providers.dart';

class SettingsScreen extends ConsumerStatefulWidget {
  const SettingsScreen({super.key});

  @override
  ConsumerState<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends ConsumerState<SettingsScreen> {
  NotificationPermissionStatus _status = NotificationPermissionStatus.unknown;
  bool _loadingStatus = true;
  bool _permissionAsked = false;
  late final AppLifecycleListener _lifecycle;

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(onResume: _refreshStatus);
    unawaited(_refreshStatus());
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    super.dispose();
  }

  Future<void> _refreshStatus() async {
    final status = await ref.read(notificationPlatformProvider).getPermissionStatus();
    if (!mounted) return;
    setState(() {
      _status = status;
      _loadingStatus = false;
    });
  }

  Future<void> _requestPermission() async {
    final granted = await ref.read(notificationPlatformProvider).requestNotificationPermission();
    if (!mounted) return;
    setState(() => _permissionAsked = !granted);
    await _refreshStatus();
  }

  Future<void> _openNotificationSettings() async {
    await ref.read(notificationPlatformProvider).openNotificationSettings();
  }

  Future<void> _requestBatteryOptimization() async {
    await ref.read(notificationPlatformProvider).requestIgnoreBatteryOptimizations();
  }

  Future<void> _toggleMaster(bool enabled) async {
    await ref.read(notificationSettingsProvider.notifier).setEnabled(enabled);
    if (enabled && _status.needsNotificationPermission && !_status.notificationsGranted) {
      await _requestPermission();
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final settings = ref.watch(notificationSettingsProvider).value ?? const NotificationSettings();

    return Scaffold(
      appBar: AppBar(title: const Text(S.settingsTitle)),
      body: ListView(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
            child: Text(
              S.notificationsSection,
              style: theme.textTheme.labelLarge?.copyWith(color: theme.colorScheme.primary),
            ),
          ),
          SwitchListTile(
            title: const Text(S.notificationsEnabledTitle),
            subtitle: const Text(S.notificationsEnabledSubtitle),
            value: settings.enabled,
            onChanged: _toggleMaster,
          ),
          SwitchListTile(
            title: const Text(S.turnNotificationsTitle),
            subtitle: const Text(S.turnNotificationsSubtitle),
            value: settings.turnNotifications,
            onChanged: settings.enabled
                ? (value) => ref.read(notificationSettingsProvider.notifier).setTurnNotifications(value)
                : null,
          ),
          if (!_loadingStatus && (_status.needsNotificationPermission || !_status.notificationsGranted)) ...[
            const Divider(),
            ListTile(
              leading: Icon(
                _status.notificationsGranted ? Icons.notifications_active_outlined : Icons.notifications_off_outlined,
                color: _status.notificationsGranted ? theme.colorScheme.primary : theme.colorScheme.error,
              ),
              title: const Text(S.notificationPermissionTitle),
              subtitle: Text(
                _status.notificationsGranted ? S.notificationPermissionGranted : S.notificationPermissionMissing,
              ),
              trailing: _status.notificationsGranted
                  ? null
                  : Wrap(
                      spacing: 4,
                      children: [
                        if (_permissionAsked)
                          TextButton(
                            onPressed: _openNotificationSettings,
                            child: const Text(S.openSystemSettings),
                          ),
                        FilledButton.tonal(
                          onPressed: _requestPermission,
                          child: const Text(S.requestPermission),
                        ),
                      ],
                    ),
            ),
          ],
          if (!_loadingStatus) ...[
            const Divider(),
            ListTile(
              leading: Icon(
                _status.ignoringBatteryOptimizations ? Icons.battery_saver : Icons.battery_alert_outlined,
                color: _status.ignoringBatteryOptimizations
                    ? theme.colorScheme.primary
                    : theme.colorScheme.tertiary,
              ),
              title: const Text(S.batteryOptimizationTitle),
              subtitle: Text(
                _status.ignoringBatteryOptimizations
                    ? S.batteryOptimizationExempt
                    : S.batteryOptimizationRestricted,
              ),
              trailing: _status.ignoringBatteryOptimizations
                  ? null
                  : FilledButton.tonal(
                      onPressed: _requestBatteryOptimization,
                      child: const Text(S.openBatterySettings),
                    ),
            ),
          ],
        ],
      ),
    );
  }
}
