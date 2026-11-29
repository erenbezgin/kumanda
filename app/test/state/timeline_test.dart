import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/json.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/timeline.dart';

SessionNotification event(int seq, Json update) => SessionNotification.fromJson({
  'sessionId': 'sess_1',
  'seq': seq,
  'ts': '2026-11-29T15:18:${(seq % 60).toString().padLeft(2, '0')}.000Z',
  'update': update,
});

Json text(String kind, String value) => {
  'sessionUpdate': kind,
  'content': {'type': 'text', 'text': value},
};

const write = {'toolCallId': 'toolu_01', 'toolName': 'Write', 'title': 'Write hello.txt', 'kind': 'edit'};

void main() {
  // The order the bridge produced in the end-to-end run: a Write denied with a note.
  final deniedWrite = [
    event(1, {'sessionUpdate': 'session_state', 'state': 'idle', 'agent': 'claude', 'cwd': r'C:\projeler\app'}),
    event(2, text('user_message_chunk', "hello.txt'ye selam yaz")),
    event(3, {'sessionUpdate': 'session_state', 'state': 'running'}),
    event(4, {
      'sessionUpdate': 'tool_call',
      ...write,
      'status': 'pending',
      'rawInput': {'file_path': 'hello.txt', 'content': 'selam'},
    }),
    event(5, {'sessionUpdate': 'permission_requested', 'permissionId': 'perm_1', 'toolCall': write}),
    event(6, {
      'sessionUpdate': 'permission_resolved',
      'permissionId': 'perm_1',
      'toolCallId': 'toolu_01',
      'optionId': 'deny',
      'decidedBy': 'client',
      'note': 'önce sor',
    }),
    event(7, {
      'sessionUpdate': 'tool_call_update',
      'toolCallId': 'toolu_01',
      'status': 'failed',
      'content': [
        {
          'type': 'content',
          'content': {'type': 'text', 'text': 'The user denied this tool call.'},
        },
      ],
    }),
    event(8, text('agent_message_chunk', 'Dosyayı ')),
    event(9, text('agent_message_chunk', 'oluşturmadım.')),
    event(10, {'sessionUpdate': 'turn_end', 'status': 'completed', 'stopReason': 'end_turn', 'isError': false}),
    event(11, {'sessionUpdate': 'session_state', 'state': 'idle'}),
  ];

  test('builds one item per message, tool call and turn end', () {
    final items = buildTimeline(deniedWrite);
    expect(items.map((i) => i.runtimeType), [NoticeItem, MessageItem, ToolCallItem, MessageItem, TurnEndItem]);

    final started = items[0] as NoticeItem;
    expect(started.kind, NoticeKind.sessionStarted);
    expect(started.text, r'C:\projeler\app');

    expect((items[1] as MessageItem).role, MessageRole.user);

    final tool = items[2] as ToolCallItem;
    expect(tool.seq, 4);
    expect(tool.call.name, 'Write');
    expect(tool.call.rawInput['content'], 'selam');
    expect(tool.status, ToolCallStatus.failed);
    expect(tool.output, 'The user denied this tool call.');
    expect(tool.permission!.permissionId, 'perm_1');
    expect(tool.resolution!.decision, PermissionDecision.deny);
    expect(tool.resolution!.note, 'önce sor');
    expect(tool.awaitingApproval, isFalse);

    final reply = items[3] as MessageItem;
    expect(reply.role, MessageRole.agent);
    expect(reply.text, 'Dosyayı oluşturmadım.'); // ACP chunks are joined
    expect(reply.seq, 8);

    expect((items[4] as TurnEndItem).end.status, TurnStatus.completed);
  });

  test('a tool call waits for approval until it is resolved', () {
    final items = buildTimeline(deniedWrite.take(5));
    final tool = items.whereType<ToolCallItem>().single;
    expect(tool.awaitingApproval, isTrue);
    expect(tool.status, ToolCallStatus.pending);
  });

  test('approvals and updates without an earlier tool_call still get an item', () {
    final items = buildTimeline([
      event(1, {'sessionUpdate': 'permission_requested', 'permissionId': 'perm_9', 'toolCall': write}),
      event(2, {'sessionUpdate': 'tool_call_update', 'toolCallId': 'toolu_77', 'status': 'completed'}),
    ]);
    final tools = items.whereType<ToolCallItem>().toList();
    expect(tools.map((t) => t.call.toolCallId), ['toolu_01', 'toolu_77']);
    expect(tools[0].awaitingApproval, isTrue);
    expect(tools[1].status, ToolCallStatus.completed);
  });

  test('a tool call between two messages keeps them apart', () {
    final items = buildTimeline([
      event(1, text('agent_message_chunk', 'Bakıyorum.')),
      event(2, {'sessionUpdate': 'tool_call', ...write}),
      event(3, text('agent_message_chunk', 'Bitti.')),
    ]);
    expect(items.whereType<MessageItem>().map((m) => m.text), ['Bakıyorum.', 'Bitti.']);
  });

  test('thoughts, agent errors and the closed state show up', () {
    final items = buildTimeline([
      event(1, text('agent_thought_chunk', 'hmm')),
      event(2, {'sessionUpdate': 'agent_error', 'message': 'session crashed'}),
      event(3, {'sessionUpdate': 'session_state', 'state': 'closed', 'reason': 'client'}),
      event(4, {'sessionUpdate': 'some_future_kind'}),
    ]);
    expect((items[0] as MessageItem).role, MessageRole.thought);
    expect((items[1] as NoticeItem).kind, NoticeKind.agentError);
    final closed = items[2] as NoticeItem;
    expect(closed.kind, NoticeKind.sessionClosed);
    expect(closed.reason, 'client');
    expect(items, hasLength(3));
  });

  test('SessionTimeline keeps events sorted and unique', () {
    var timeline = SessionTimeline.empty.add(deniedWrite[5]).add(deniedWrite[9]);
    timeline = timeline.add(deniedWrite[9]); // duplicate
    expect(timeline.events.map((e) => e.seq), [6, 10]);
    timeline = timeline.merge(deniedWrite.take(7), historyLoaded: true, hasOlder: false);
    expect(timeline.events.map((e) => e.seq), [1, 2, 3, 4, 5, 6, 7, 10]);
    expect(timeline.historyLoaded, isTrue);
    expect(timeline.firstSeq, 1);
    expect(timeline.items.whereType<ToolCallItem>().single.resolution, isNotNull);
  });
}
