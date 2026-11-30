/// Notification preferences kept alongside pairing choices in secure storage.
library;

import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../protocol/json.dart';

class NotificationSettings {
  const NotificationSettings({this.enabled = true, this.turnNotifications = true});

  factory NotificationSettings.fromJson(Json json) => NotificationSettings(
    enabled: optBool(json, 'enabled') ?? true,
    turnNotifications: optBool(json, 'turnNotifications') ?? true,
  );

  /// Master switch: keeps the foreground service running and shows notifications.
  final bool enabled;

  /// Low-priority notifications when a turn finishes or an agent error arrives.
  final bool turnNotifications;

  NotificationSettings copyWith({bool? enabled, bool? turnNotifications}) => NotificationSettings(
    enabled: enabled ?? this.enabled,
    turnNotifications: turnNotifications ?? this.turnNotifications,
  );

  Json toJson() => {'enabled': enabled, 'turnNotifications': turnNotifications};

  @override
  bool operator ==(Object other) =>
      other is NotificationSettings && other.enabled == enabled && other.turnNotifications == turnNotifications;

  @override
  int get hashCode => Object.hash(enabled, turnNotifications);
}

abstract interface class NotificationSettingsStorage {
  Future<String?> read();
  Future<void> write(String value);
}

class SecureNotificationSettingsStorage implements NotificationSettingsStorage {
  const SecureNotificationSettingsStorage([this._storage = const FlutterSecureStorage()]);

  static const _key = 'kumanda.notificationSettings';
  final FlutterSecureStorage _storage;

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String value) => _storage.write(key: _key, value: value);
}

/// For tests.
class MemoryNotificationSettingsStorage implements NotificationSettingsStorage {
  MemoryNotificationSettingsStorage([this.value]);

  String? value;

  @override
  Future<String?> read() async => value;

  @override
  Future<void> write(String value) async => this.value = value;
}

final notificationSettingsStorageProvider = Provider<NotificationSettingsStorage>(
  (ref) => const SecureNotificationSettingsStorage(),
);

final notificationSettingsProvider = AsyncNotifierProvider<NotificationSettingsNotifier, NotificationSettings>(
  NotificationSettingsNotifier.new,
);

class NotificationSettingsNotifier extends AsyncNotifier<NotificationSettings> {
  @override
  Future<NotificationSettings> build() async {
    try {
      final text = await ref.watch(notificationSettingsStorageProvider).read();
      if (text == null) return const NotificationSettings();
      return NotificationSettings.fromJson(asJson(jsonDecode(text), 'notificationSettings'));
    } catch (_) {
      return const NotificationSettings();
    }
  }

  NotificationSettings get _current => state.value ?? const NotificationSettings();

  Future<void> _save(NotificationSettings settings) async {
    state = AsyncData(settings);
    try {
      await ref.read(notificationSettingsStorageProvider).write(jsonEncode(settings.toJson()));
    } catch (_) {
      // Best effort; failing to persist must not break the toggle in UI.
    }
  }

  Future<void> setEnabled(bool enabled) => _save(_current.copyWith(enabled: enabled));

  Future<void> setTurnNotifications(bool enabled) => _save(_current.copyWith(turnNotifications: enabled));
}
