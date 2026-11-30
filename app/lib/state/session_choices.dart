/// The new-session choices the app remembers: per agent the last backend,
/// model and effort, plus the IDE to open sessions in.
///
/// Kept in flutter_secure_storage next to the pairing, to avoid another
/// storage dependency; nothing in here is secret.
library;

import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../protocol/json.dart';
import '../protocol/models.dart';

/// Backend, model and effort for one agent; null fields mean "the default".
class SessionChoice {
  const SessionChoice({this.backend, this.model, this.effort});

  factory SessionChoice.fromJson(Json json) => SessionChoice(
    backend: optString(json, 'backend'),
    model: optString(json, 'model'),
    effort: optString(json, 'effort'),
  );

  final String? backend;
  final String? model;
  final String? effort;

  Json toJson() => {'backend': ?backend, 'model': ?model, 'effort': ?effort};

  @override
  bool operator ==(Object other) =>
      other is SessionChoice && other.backend == backend && other.model == model && other.effort == effort;

  @override
  int get hashCode => Object.hash(backend, model, effort);

  @override
  String toString() => 'SessionChoice($backend, $model, $effort)';
}

class SessionChoices {
  const SessionChoices({this.lastAgent, this.byAgent = const {}, this.startIde, this.lastIde});

  factory SessionChoices.fromJson(Json json) {
    final byAgent = optJson(json, 'byAgent') ?? const {};
    return SessionChoices(
      lastAgent: optString(json, 'lastAgent'),
      byAgent: {
        for (final entry in byAgent.entries)
          if (entry.value is Json) entry.key: SessionChoice.fromJson(entry.value! as Json),
      },
      startIde: optString(json, 'startIde'),
      lastIde: optString(json, 'lastIde'),
    );
  }

  final String? lastAgent;
  final Map<String, SessionChoice> byAgent;

  /// The IDE to open a new session's folder in, or null for none.
  final String? startIde;

  /// The IDE last used with "open on PC".
  final String? lastIde;

  Json toJson() => {
    'lastAgent': ?lastAgent,
    'byAgent': {for (final entry in byAgent.entries) entry.key: entry.value.toJson()},
    'startIde': ?startIde,
    'lastIde': ?lastIde,
  };
}

/// [remembered] checked against what [agent] offers now: a backend that is
/// gone or cannot run falls back to the default, a model the backend no
/// longer lists to the default model, an effort the model does not take to
/// the model's own default.
SessionChoice resolveChoice(AgentInfo agent, SessionChoice? remembered) {
  if (agent.backends.isEmpty) return const SessionChoice(); // older bridge: no options
  final wanted = agent.backend(remembered?.backend);
  final backend = wanted != null && wanted.isAvailable ? wanted : agent.backend();
  if (backend == null) return const SessionChoice();
  final keep = remembered != null && backend.id == remembered.backend;
  final model = keep && backend.model(remembered.model) != null ? remembered.model : null;
  final efforts = backend.effortsFor(model);
  final effort = keep && efforts.contains(remembered.effort)
      ? remembered.effort
      : (model == null ? null : backend.model(model)?.defaultEffort);
  return SessionChoice(backend: backend.id, model: model, effort: efforts.contains(effort) ? effort : null);
}

abstract interface class ChoicesStorage {
  Future<String?> read();
  Future<void> write(String value);
}

class SecureChoicesStorage implements ChoicesStorage {
  const SecureChoicesStorage([this._storage = const FlutterSecureStorage()]);

  static const _key = 'kumanda.sessionChoices';
  final FlutterSecureStorage _storage;

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String value) => _storage.write(key: _key, value: value);
}

/// For tests.
class MemoryChoicesStorage implements ChoicesStorage {
  MemoryChoicesStorage([this.value]);

  String? value;

  @override
  Future<String?> read() async => value;

  @override
  Future<void> write(String value) async => this.value = value;
}

final choicesStorageProvider = Provider<ChoicesStorage>((ref) => const SecureChoicesStorage());

final sessionChoicesProvider = AsyncNotifierProvider<SessionChoicesNotifier, SessionChoices>(
  SessionChoicesNotifier.new,
);

class SessionChoicesNotifier extends AsyncNotifier<SessionChoices> {
  @override
  Future<SessionChoices> build() async {
    try {
      final text = await ref.watch(choicesStorageProvider).read();
      if (text == null) return const SessionChoices();
      return SessionChoices.fromJson(asJson(jsonDecode(text), 'choices'));
    } catch (_) {
      return const SessionChoices(); // unreadable or no storage: start fresh
    }
  }

  SessionChoices get _current => state.value ?? const SessionChoices();

  Future<void> _save(SessionChoices choices) async {
    state = AsyncData(choices);
    try {
      await ref.read(choicesStorageProvider).write(jsonEncode(choices.toJson()));
    } catch (_) {
      // Remembering is a convenience; a failed write must not block a session.
    }
  }

  /// After a session started: remember what was picked for [agent].
  Future<void> rememberSession(String agent, SessionChoice choice, {required String? startIde}) {
    final current = _current;
    return _save(SessionChoices(
      lastAgent: agent,
      byAgent: {...current.byAgent, agent: choice},
      startIde: startIde,
      lastIde: startIde ?? current.lastIde,
    ));
  }

  Future<void> rememberIde(String ide) {
    final current = _current;
    return _save(SessionChoices(
      lastAgent: current.lastAgent,
      byAgent: current.byAgent,
      startIde: current.startIde,
      lastIde: ide,
    ));
  }
}
