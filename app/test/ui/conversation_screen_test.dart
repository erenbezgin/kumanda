import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/ui/conversation_screen.dart';
import 'package:kumanda/ui/session_screen.dart';

import '../support/app_harness.dart';

Json _page(List<Json> items, {required int start, required int end, bool hasMore = false, bool active = false}) => {
  'conversationId': 'c1',
  'title': 'Arayüzü yenile',
  'cwd': r'C:\projeler\app',
  'updatedAt': '2026-12-30T10:00:00Z',
  'active': active,
  'items': items,
  'start': start,
  'end': end,
  'hasMore': hasMore,
};

Json _item(String id, String role, String text) => {'id': id, 'role': role, 'text': text};

void main() {
  Future<void> open(AppHarness app, Json page) async {
    await app.connect();
    await app.show(const ConversationScreen(conversationId: 'c1'));
    app.socket.reply(app.socket.lastRequest('conversations/read'), page);
    await app.ticks();
  }

  appTest('new lines arrive on their own and older ones on request', (app) async {
    await open(
      app,
      _page(
        [_item('1', 'user', 'Merhaba'), _item('2', 'tool', 'a.py'), _item('3', 'tool', 'b.py')],
        start: 100,
        end: 200,
        hasMore: true,
        active: true,
      ),
    );
    expect(find.text('Merhaba'), findsOneWidget);
    expect(find.textContaining('2 adım'), findsOneWidget);
    expect(find.textContaining(S.liveNow), findsOneWidget);

    await app.tester.pump(followInterval);
    var request = app.socket.lastRequest('conversations/read');
    expect((request['params'] as Json)['after'], 200);
    // An item seen before must not be shown twice.
    app.socket.reply(
      request,
      _page([_item('3', 'tool', 'b.py'), _item('4', 'agent', 'Bitti')], start: 200, end: 260, active: true),
    );
    await app.ticks();
    expect(find.text('Bitti'), findsOneWidget);
    expect(find.textContaining('2 adım'), findsOneWidget);

    await app.tester.tap(find.text(S.loadOlder));
    await app.ticks();
    request = app.socket.sent.lastWhere(
      (m) => m['method'] == 'conversations/read' && (m['params'] as Json).containsKey('before'),
    );
    expect((request['params'] as Json)['before'], 100);
    app.socket.reply(request, _page([_item('0', 'user', 'En baş')], start: 0, end: 100));
    await app.ticks();
    expect(find.text('En baş'), findsOneWidget);
    expect(find.text(S.loadOlder), findsNothing);
  });

  appTest('writing continues a copy and sends the text once', (app) async {
    await open(app, _page([_item('1', 'user', 'Merhaba')], start: 0, end: 10));
    await app.tester.enterText(find.byType(TextField), 'devam et');
    await app.tester.tap(find.byTooltip(S.send));
    await app.ticks();
    final created = app.socket.lastRequest('session/new');
    expect((created['params'] as Json)['resume'], 'c1');
    app.socket.reply(created, {'sessionId': 's9', 'agent': 'claude', 'cwd': r'C:\projeler\app'});
    await app.settlePage();
    expect(find.byType(SessionScreen), findsOneWidget);
    final prompts = app.socket.sent.where((m) => m['method'] == 'session/prompt').toList();
    expect(prompts, hasLength(1));
    expect(prompts.single['params'].toString(), contains('devam et'));
  });

  appTest('while the PC still works, continuing asks first', (app) async {
    await open(app, _page([_item('1', 'user', 'Merhaba')], start: 0, end: 10, active: true));
    await app.tester.enterText(find.byType(TextField), 'devam et');
    await app.tester.tap(find.byTooltip(S.send));
    await app.settlePage();
    expect(find.text(S.continueActiveTitle), findsOneWidget);
    await app.tester.tap(find.text(S.cancel));
    await app.settlePage();
    expect(app.socket.sent.where((m) => m['method'] == 'session/new'), isEmpty);
    expect(find.text('devam et'), findsOneWidget);
  });
}
