import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/ui/talk_screen.dart';

import '../support/app_harness.dart';

void main() {
  appTest('speak, wait, hear the answer, speak again', (app) async {
    await app.connect(sessions: [fakeSession('s1')]);
    await app.show(const TalkScreen(sessionId: 's1'));
    expect(find.text(S.talkListening), findsOneWidget);
    app.phone.hear('testleri çalıştır');
    await app.ticks();
    expect(app.socket.lastRequest('session/prompt')['params'].toString(), contains('testleri çalıştır'));

    await app.userSays('s1', 'testleri çalıştır');
    await app.state('s1', 'running');
    expect(find.text(S.talkWorking), findsOneWidget);
    await app.agentSays('s1', '**Hepsi** geçti.');
    await app.state('s1', 'idle');
    expect(app.phone.spoken.last, ['Hepsi geçti.']);
    app.phone.finishSpeaking();
    await app.ticks();
    expect(app.phone.listens, 2);
  });

  appTest('a spoken yes never approves anything', (app) async {
    await app.connect(sessions: [fakeSession('s1', state: 'running')]);
    await app.show(const TalkScreen(sessionId: 's1'));
    await app.askToRun('s1', 'p1', 'npm install');
    expect(app.phone.spoken.last, [S.talkNeedsApproval]);
    expect(app.phone.listens, 0);
    app.phone.hear('evet onayla');
    app.phone.finishSpeaking();
    await app.ticks();
    expect(app.phone.listens, 0);
    expect(app.socket.sent.where((Json m) => m['id'] == 'p1'), isEmpty);
    expect(app.socket.sent.where((Json m) => m['method'] == 'session/prompt'), isEmpty);
    expect(find.text(S.talkApprovalNote), findsOneWidget);
  });
}
