import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/git_models.dart';
import 'package:kumanda/state/projects.dart';
import 'package:kumanda/ui/git/commit_screen.dart';
import 'package:kumanda/ui/guide_screen.dart';

import '../support/app_harness.dart';

void main() {
  final status = GitStatus.fromJson({
    'root': r'C:\p\app',
    'head': 'abc123',
    'branch': 'main',
    'files': [
      {'path': 'lib/a.dart', 'kind': 'modified', 'additions': 3},
      {'path': '.env', 'kind': 'untracked'},
    ],
  });

  appTest('only the ticked files are sent, with the version that was seen', (app) async {
    await app.connect();
    await app.show(NewCommitScreen(path: r'C:\p\app', status: status));
    await app.tester.tap(find.text('Kaydet'));
    await app.ticks();
    expect(find.text(S.commitNeedsMessage), findsOneWidget);

    await app.tester.tap(find.byKey(const ValueKey('commit-.env')));
    await app.tester.enterText(find.byType(TextField), 'Girişi düzelt');
    await app.tester.tap(find.text('Kaydet'));
    await app.ticks();
    final request = app.socket.lastRequest('git/commit');
    expect(request['params'], {
      'path': r'C:\p\app',
      'files': ['lib/a.dart'],
      'message': 'Girişi düzelt',
      'head': 'abc123',
    });
    // A refusal names the file and keeps what was written.
    app.socket.replyError(request, -32011, '.env: gizli');
    await app.ticks();
    expect(find.text('.env: gizli'), findsOneWidget);
    expect(find.text('Girişi düzelt'), findsOneWidget);
  });

  test('a separate copy belongs to its project', () {
    expect(projectFolder(r'C:\p\app\.kumanda\giris-1a2b'), r'C:\p\app');
    expect(folderKey(r'C:\p\app\.kumanda\giris-1a2b\'), folderKey('c:/p/app'));
    expect(isSeparateCopy(r'C:\p\app\.kumanda'), isFalse);
    expect(isSeparateCopy(r'C:\p\app'), isFalse);
  });

  appTest('the guide leads through its pages and then is done', (app) async {
    await app.connect();
    var done = 0;
    await app.show(GuideScreen(onDone: () => done++));
    expect(find.text(S.guideWelcomeTitle), findsOneWidget);
    for (var i = 0; i < 3; i++) {
      await app.tester.tap(find.text(S.guideNext));
      await app.settlePage();
    }
    await app.tester.tap(find.text(S.guideStart));
    await app.ticks();
    expect(done, 1);
  });
}
