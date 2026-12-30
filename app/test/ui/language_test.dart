import 'dart:io';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/app.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/state/app_settings.dart';

import '../support/app_harness.dart';

void main() {
  tearDown(() => S.language = AppLanguage.tr);

  appTest('a new user sees the guide first, and can change the language later', (app) async {
    await app.connect();
    await app.container.read(appSettingsProvider.future);
    final settings = app.container.read(appSettingsProvider.notifier);
    await settings.setLanguage(AppLanguage.tr);
    await app.tester.pumpWidget(UncontrolledProviderScope(container: app.container, child: const KumandaApp()));
    await app.settlePage();
    expect(find.text('Bilgisayarındaki ajan cebinde'), findsOneWidget);

    await app.tester.tap(find.text('Geç'));
    await app.settlePage();
    expect(find.text('Ayarlar'), findsOneWidget);
    expect(app.container.read(appSettingsProvider).value!.guideSeen, isTrue);

    await settings.setLanguage(AppLanguage.en);
    await app.settlePage();
    expect(find.text('Settings'), findsOneWidget);
    expect(find.text('Ayarlar'), findsNothing);
    // It is remembered.
    expect(AppSettings.fromJson(app.container.read(appSettingsProvider).value!.toJson()).language, AppLanguage.en);
  });

  test('no text is left in Turkish only', () {
    final turkish = RegExp('[çğıöşüÇĞİÖŞÜ]');
    final plain = RegExp(r'static const (\w+)\s*=');
    for (final line in File('lib/l10n/strings.dart').readAsLinesSync()) {
      if (plain.hasMatch(line)) expect(turkish.hasMatch(line), isFalse, reason: line);
    }
  });
}
