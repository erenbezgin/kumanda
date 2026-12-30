/// How the app looks and whether the first-run guide was seen, kept on the phone.
library;

import 'dart:convert';

import 'package:flutter/material.dart' show ThemeMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../l10n/strings.dart';
import '../protocol/json.dart';

/// A request the user gives often, one tap away in every project.
class ReadyJob {
  const ReadyJob({required this.name, required this.text});

  final String name;
  final String text;

  static List<ReadyJob> get builtIn => [
    ReadyJob(name: S.jobTests, text: S.jobTestsText),
    ReadyJob(name: S.jobBugs, text: S.jobBugsText),
    ReadyJob(name: S.jobWhat, text: S.jobWhatText),
    ReadyJob(name: S.jobExplain, text: S.jobExplainText),
  ];
}

class AppSettings {
  const AppSettings({this.themeMode = ThemeMode.system, this.guideSeen = false, this.jobs = const [], this.language});

  factory AppSettings.fromJson(Json json) => AppSettings(
    themeMode: ThemeMode.values.asNameMap()[optString(json, 'theme')] ?? ThemeMode.system,
    guideSeen: optBool(json, 'guideSeen') ?? false,
    language: AppLanguage.values.asNameMap()[optString(json, 'language')],
    jobs: [
      for (final job in optList(json, 'jobs'))
        if (job is Json && job['name'] is String && job['text'] is String)
          ReadyJob(name: job['name']! as String, text: job['text']! as String),
    ],
  );

  final ThemeMode themeMode;
  final bool guideSeen;

  /// Null follows the phone: Turkish on a Turkish phone, English elsewhere.
  final AppLanguage? language;

  /// The user's own, besides [ReadyJob.builtIn].
  final List<ReadyJob> jobs;

  AppSettings copyWith({ThemeMode? themeMode, bool? guideSeen, List<ReadyJob>? jobs, AppLanguage? language}) => AppSettings(
    themeMode: themeMode ?? this.themeMode,
    guideSeen: guideSeen ?? this.guideSeen,
    jobs: jobs ?? this.jobs,
    language: language ?? this.language,
  );

  Json toJson() => {
    'theme': themeMode.name,
    'guideSeen': guideSeen,
    'language': ?language?.name,
    if (jobs.isNotEmpty)
      'jobs': [
        for (final job in jobs) {'name': job.name, 'text': job.text},
      ],
  };
}

abstract interface class AppSettingsStorage {
  Future<String?> read();
  Future<void> write(String value);
}

class SecureAppSettingsStorage implements AppSettingsStorage {
  const SecureAppSettingsStorage([this._storage = const FlutterSecureStorage()]);

  static const _key = 'kumanda.appSettings';
  final FlutterSecureStorage _storage;

  @override
  Future<String?> read() => _storage.read(key: _key);

  @override
  Future<void> write(String value) => _storage.write(key: _key, value: value);
}

/// For tests.
class MemoryAppSettingsStorage implements AppSettingsStorage {
  MemoryAppSettingsStorage([this.value]);

  String? value;

  @override
  Future<String?> read() async => value;

  @override
  Future<void> write(String value) async => this.value = value;
}

final appSettingsStorageProvider = Provider<AppSettingsStorage>((ref) => const SecureAppSettingsStorage());

final appSettingsProvider = AsyncNotifierProvider<AppSettingsNotifier, AppSettings>(AppSettingsNotifier.new);

class AppSettingsNotifier extends AsyncNotifier<AppSettings> {
  @override
  Future<AppSettings> build() async {
    try {
      final text = await ref.watch(appSettingsStorageProvider).read();
      if (text == null) return const AppSettings();
      return AppSettings.fromJson(asJson(jsonDecode(text), 'appSettings'));
    } catch (_) {
      return const AppSettings(); // unreadable or no storage: start fresh
    }
  }

  Future<void> _save(AppSettings settings) async {
    state = AsyncData(settings);
    try {
      await ref.read(appSettingsStorageProvider).write(jsonEncode(settings.toJson()));
    } catch (_) {
      // A look that is not remembered must not break the app.
    }
  }

  AppSettings get _current => state.value ?? const AppSettings();

  Future<void> setThemeMode(ThemeMode mode) => _save(_current.copyWith(themeMode: mode));

  Future<void> setLanguage(AppLanguage language) => _save(_current.copyWith(language: language));

  Future<void> addJob(ReadyJob job) => _save(_current.copyWith(jobs: [..._current.jobs, job]));

  Future<void> removeJob(ReadyJob job) =>
      _save(_current.copyWith(jobs: [for (final other in _current.jobs) if (!identical(other, job)) other]));

  Future<void> setGuideSeen({bool seen = true}) => _save(_current.copyWith(guideSeen: seen));
}
