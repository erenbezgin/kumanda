/// Appearance, notifications and Android system permission settings.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../notifications/notification_platform.dart';
import '../state/app_settings.dart';
import '../state/bridge_store.dart';
import '../state/notification_settings.dart';
import '../state/providers.dart';
import 'connection_diagnosis_screen.dart';
import 'guide_screen.dart';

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

  Future<void> _forgetPairing() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text(S.forgetPairing),
        content: const Text(S.forgetPairingQuestion),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text(S.forget)),
        ],
      ),
    );
    if (confirmed ?? false) await ref.read(pairingProvider.notifier).forget();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final settings = ref.watch(notificationSettingsProvider).value ?? const NotificationSettings();
    final appearance = ref.watch(appSettingsProvider).value ?? const AppSettings();

    return Scaffold(
      appBar: AppBar(title: const Text(S.settingsTitle)),
      body: ListView(
        children: [
          const _SectionTitle(S.appearanceSection),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            child: SegmentedButton<ThemeMode>(
              segments: const [
                ButtonSegment(value: ThemeMode.system, label: Text(S.themeSystem)),
                ButtonSegment(value: ThemeMode.light, label: Text(S.themeLight)),
                ButtonSegment(value: ThemeMode.dark, label: Text(S.themeDark)),
              ],
              showSelectedIcon: false,
              selected: {appearance.themeMode},
              onSelectionChanged: (choice) => ref.read(appSettingsProvider.notifier).setThemeMode(choice.single),
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            child: SegmentedButton<AppLanguage>(
              segments: [
                for (final language in AppLanguage.values) ButtonSegment(value: language, label: Text(language.title)),
              ],
              showSelectedIcon: false,
              selected: {S.language},
              onSelectionChanged: (choice) => ref.read(appSettingsProvider.notifier).setLanguage(choice.single),
            ),
          ),
          const _SectionTitle(S.notificationsSection),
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
          _SectionTitle(S.computerSection),
          if (ref.watch(pairingProvider).value case final pairing?)
            ListTile(
              leading: const Icon(Icons.computer),
              title: Text((ref.watch(bridgeStatusProvider).address ?? pairing.primary).label),
              subtitle: Text(
                S.connectedTo(
                  (ref.watch(bridgeStatusProvider).address ?? pairing.primary).label,
                  ref.watch(bridgeStoreProvider.select((s) => s.bridgeVersion)),
                  tailscale: (ref.watch(bridgeStatusProvider).address ?? pairing.primary).isTailscale,
                ),
              ),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => Navigator.of(context).push(
                MaterialPageRoute<void>(builder: (_) => const ConnectionDiagnosisScreen()),
              ),
            ),
          ListTile(
            leading: const Icon(Icons.school_outlined),
            title: Text(S.guideAgain),
            onTap: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (context) => GuideScreen(onDone: () => Navigator.of(context).pop()),
              ),
            ),
          ),
          ListTile(
            leading: Icon(Icons.link_off, color: theme.colorScheme.error),
            title: const Text(S.forgetPairing),
            onTap: _forgetPairing,
          ),
          const SizedBox(height: 24),
        ],
      ),
    );
  }
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
      child: Text(text, style: theme.textTheme.labelLarge?.copyWith(color: theme.colorScheme.primary)),
    );
  }
}
