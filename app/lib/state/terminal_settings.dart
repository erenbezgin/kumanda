/// Terminal preferences kept in flutter_secure_storage alongside the other
/// app settings: whether the §5.4 warning was acknowledged and the user's
/// saved quick commands.
///
/// The unlock grant is never stored here (memory only).
library;

import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../protocol/json.dart';
import '../protocol/terminal_models.dart';

class TerminalSettings {
  const TerminalSettings({
    this.warningAccepted = false,
    this.quickCommands = const [],
  });

  factory TerminalSettings.fromJson(Json json) {
    final commands = <TerminalQuickCommand>[];
    for (final item in optList(json, 'quickCommands')) {
      if (item is Json) {
        try {
          commands.add(TerminalQuickCommand.fromJson(item));
        } on FormatException {
          // Skip malformed entries rather than dropping the whole list.
        }
      }
    }
    return TerminalSettings(
      warningAccepted: optBool(json, 'warningAccepted') ?? false,
      quickCommands: List.unmodifiable(commands),
    );
  }

  final bool warningAccepted;
  final List<TerminalQuickCommand> quickCommands;

  TerminalSettings copyWith({
    bool? warningAccepted,
    List<TerminalQuickCommand>? quickCommands,
  }) => TerminalSettings(
    warningAccepted: warningAccepted ?? this.warningAccepted,
    quickCommands: quickCommands ?? this.quickCommands,
  );

  Json toJson() => {
    'warningAccepted': warningAccepted,
    'quickCommands': [for (final cmd in quickCommands) cmd.toJson()],
  };
}

abstract interface class TerminalSettingsStorage {
  Future<String?> read();
  Future<void> write(String value);
}

class SecureTerminalSettingsStorage implements TerminalSettingsStorage {
  const SecureTerminalSettingsStorage([this._storage = const FlutterSecureStorage()]);

  static const _key = 'kumanda.terminalSettings';
  final FlutterSecureStorage _storage;

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String value) => _storage.write(key: _key, value: value);
}

/// For tests.
class MemoryTerminalSettingsStorage implements TerminalSettingsStorage {
  MemoryTerminalSettingsStorage([this.value]);

  String? value;

  @override
  Future<String?> read() async => value;

  @override
  Future<void> write(String value) async => this.value = value;
}

final terminalSettingsStorageProvider = Provider<TerminalSettingsStorage>(
  (ref) => const SecureTerminalSettingsStorage(),
);

final terminalSettingsProvider =
    AsyncNotifierProvider<TerminalSettingsNotifier, TerminalSettings>(
      TerminalSettingsNotifier.new,
    );

class TerminalSettingsNotifier extends AsyncNotifier<TerminalSettings> {
  int _nextId = 1;

  @override
  Future<TerminalSettings> build() async {
    try {
      final text = await ref.watch(terminalSettingsStorageProvider).read();
      if (text == null) return const TerminalSettings();
      return TerminalSettings.fromJson(asJson(jsonDecode(text), 'terminalSettings'));
    } catch (_) {
      return const TerminalSettings();
    }
  }

  TerminalSettings get _current => state.value ?? const TerminalSettings();

  Future<void> _save(TerminalSettings settings) async {
    state = AsyncData(settings);
    try {
      await ref.read(terminalSettingsStorageProvider).write(jsonEncode(settings.toJson()));
    } catch (_) {
      // Best effort; failing to persist must not break the terminal UI.
    }
  }

  Future<void> acceptWarning() => _save(_current.copyWith(warningAccepted: true));

  Future<void> addQuickCommand({
    required String label,
    required String command,
    required bool sendEnter,
  }) {
    final id = 'qc_${DateTime.now().microsecondsSinceEpoch}_${_nextId++}';
    final entry = TerminalQuickCommand(
      id: id,
      label: label.trim(),
      command: command,
      sendEnter: sendEnter,
    );
    return _save(
      _current.copyWith(
        quickCommands: List.unmodifiable([..._current.quickCommands, entry]),
      ),
    );
  }

  Future<void> updateQuickCommand(TerminalQuickCommand updated) {
    final next = [
      for (final cmd in _current.quickCommands)
        if (cmd.id == updated.id) updated else cmd,
    ];
    return _save(_current.copyWith(quickCommands: List.unmodifiable(next)));
  }

  Future<void> removeQuickCommand(String id) {
    final next = [
      for (final cmd in _current.quickCommands)
        if (cmd.id != id) cmd,
    ];
    return _save(_current.copyWith(quickCommands: List.unmodifiable(next)));
  }
}
