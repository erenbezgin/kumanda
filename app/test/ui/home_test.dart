import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/projects.dart';
import 'package:kumanda/ui/home_shell.dart';
import 'package:kumanda/ui/now_screen.dart';
import 'package:kumanda/ui/projects_screen.dart';
import 'package:kumanda/ui/session_screen.dart';

import '../support/app_harness.dart';

Json _turn({String status = 'completed', int files = 3, String? verification = 'passed', DateTime? endedAt}) => {
  'status': status,
  'endedAt': (endedAt ?? DateTime.now()).toUtc().toIso8601String(),
  'durationMs': 1000,
  'changedFiles': files,
  'verification': ?verification,
};

void main() {
  Iterable<Json> answers(AppHarness app, String id) => app.socket.sent.where((m) => m['id'] == id);

  appTest('sessions are sorted into waiting, working, finished today and open', (app) async {
    final now = DateTime.now();
    await app.connect(
      sessions: [
        fakeSession('w', state: 'running', title: 'Girişi düzelt'),
        fakeSession('d', title: 'Testleri çalıştır', lastTurn: _turn()),
        fakeSession('o', title: 'Dünkü iş', lastTurn: _turn(endedAt: now.subtract(const Duration(days: 2)))),
        fakeSession('c', state: 'closed', title: 'Eski iş', createdAt: now.subtract(const Duration(days: 9))),
      ],
    );
    await app.show(const NowScreen());
    double y(String text) => app.tester.getTopLeft(find.text(text)).dy;
    expect(y(S.workingNow) < y('Girişi düzelt'), isTrue);
    expect(y('Girişi düzelt') < y(S.doneToday), isTrue);
    expect(y(S.doneToday) < y('Testleri çalıştır'), isTrue);
    expect(y('Testleri çalıştır') < y(S.readyToContinue), isTrue);
    expect(y(S.readyToContinue) < y('Dünkü iş'), isTrue);
    expect(find.text('Eski iş'), findsNothing);
    expect(find.textContaining('3 dosya değişti, testler geçti'), findsNWidgets(2));

    // Asking moves it from working to waiting; it is not shown twice.
    await app.askToRun('w', 'p1', 'npm test');
    expect(find.text(S.waitingForYou), findsOneWidget);
    expect(find.text(S.workingNow), findsNothing);
  });

  appTest('a harmless request is answered in place', (app) async {
    await app.connect(sessions: [fakeSession('s1', state: 'running', title: 'x')]);
    await app.show(const NowScreen());
    await app.askToRun('s1', 'p1', 'git status');
    await app.tester.tap(find.text(S.approve));
    await app.ticks();
    expect(answers(app, 'p1'), hasLength(1));
    expect(app.tester.widget<FilledButton>(find.byType(FilledButton)).onPressed, isNull);
  });

  appTest('a dangerous, long or unknown request has no approve button here', (app) async {
    await app.connect(sessions: [fakeSession('s1', state: 'running', title: 'x')]);
    await app.show(const NowScreen());
    for (final (index, command) in ['rm -rf build', 'git push --force', 'echo ${'a' * 300}'].indexed) {
      await app.askToRun('s1', 'p$index', command);
    }
    expect(find.text(S.approve), findsNothing);
    expect(find.text(S.lookFirst), findsNWidgets(3));
    await app.tester.tap(find.text(S.seeDetails).first);
    await app.settlePage();
    expect(find.byType(SessionScreen), findsOneWidget);
    expect(answers(app, 'p0'), isEmpty);
  });

  appTest('a title and a result appear as events come in', (app) async {
    await app.connect(sessions: [fakeSession('s1')]);
    await app.show(const NowScreen());
    expect(find.text(S.untitledTask), findsOneWidget);
    await app.userSays('s1', 'Hataları\n bul');
    await app.state('s1', 'running');
    expect(find.text('Hataları bul'), findsOneWidget);
    await app.event('s1', {'sessionUpdate': 'turn_end', 'status': 'completed', 'isError': false, 'durationMs': 5});
    await app.state('s1', 'idle');
    expect(find.text(S.doneToday), findsOneWidget);
  });

  appTest('back leads to the first tab before leaving the app', (app) async {
    await app.connect();
    await app.show(const HomeShell());
    await app.tester.tap(find.text(S.navProjects));
    await app.settlePage();
    expect(find.byType(ProjectsScreen), findsOneWidget);
    await app.tester.binding.handlePopRoute();
    await app.settlePage();
    expect(find.byType(NowScreen), findsOneWidget);
  });

  test('one folder written two ways is one project, newest first', () {
    SessionInfo session(String id, String cwd, int day) =>
        SessionInfo.fromJson(fakeSession(id, cwd: cwd, createdAt: DateTime(2026, 1, day)));
    final projects = projectsOf(
      const [FolderEntry(name: 'app', path: r'C:\p\app'), FolderEntry(name: 'bos', path: r'C:\p\bos')],
      [session('1', 'c:/p/app/', 2), session('2', r'C:\p\diger', 5)],
    );
    expect(projects.map((p) => p.name), ['diger', 'app', 'bos']);
    expect(projects[1].sessions.single.sessionId, '1');
  });

  appTest('a ready job fills the box, and sending starts a session with it', (app) async {
    await app.connect();
    await app.show(const ProjectScreen(path: r'C:\projeler\app'));
    await app.tester.tap(find.text(S.jobTests));
    await app.ticks();
    expect(find.text(S.jobTestsText), findsOneWidget);
    expect(app.socket.sent.where((m) => m['method'] == 'session/new'), isEmpty);
    await app.tester.tap(find.byTooltip(S.send));
    await app.ticks();
    final created = app.socket.lastRequest('session/new');
    expect((created['params'] as Json)['cwd'], r'C:\projeler\app');
    app.socket.reply(created, {'sessionId': 's7', 'agent': 'claude', 'cwd': r'C:\projeler\app'});
    await app.settlePage();
    expect(app.socket.lastRequest('session/prompt')['params'].toString(), contains(S.jobTestsText));
  });

  appTest('own ready jobs can be added and removed', (app) async {
    await app.connect();
    await app.show(const ProjectScreen(path: r'C:\projeler\app'));
    await app.tester.dragUntilVisible(find.text(S.addJob), find.byType(ListView).last, const Offset(-200, 0));
    await app.settlePage();
    await app.tester.tap(find.text(S.addJob));
    await app.settlePage();
    await app.tester.enterText(find.widgetWithText(TextField, S.jobNameLabel), 'Yayınla');
    await app.tester.enterText(find.widgetWithText(TextField, S.jobTextLabel), 'Yeni sürümü hazırla');
    await app.ticks();
    await app.tester.tap(find.widgetWithText(FilledButton, S.addJob));
    await app.settlePage();
    await app.tester.ensureVisible(find.text('Yayınla'));
    await app.ticks();
    await app.tester.tap(find.text('Yayınla'));
    await app.ticks();
    expect(find.text('Yeni sürümü hazırla'), findsOneWidget);

    final chip = app.tester.widget<InputChip>(find.widgetWithText(InputChip, 'Yayınla'));
    chip.onDeleted!();
    await app.settlePage();
    await app.tester.tap(find.widgetWithText(FilledButton, S.delete));
    await app.settlePage();
    expect(find.text('Yayınla'), findsNothing);
  });
}
