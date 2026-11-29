import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/jsonrpc.dart';

void main() {
  group('RpcMessage.parse', () {
    test('a notification has a method and no id', () {
      final message = RpcMessage.parse(
        '{"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s", "seq": 1}}',
      );
      expect(message, isA<RpcNotification>());
      final notification = message as RpcNotification;
      expect(notification.method, 'session/update');
      expect(notification.params['seq'], 1);
    });

    test('a request from the bridge keeps its string id', () {
      final message = RpcMessage.parse(
        '{"jsonrpc": "2.0", "id": "perm_7a36", "method": "session/request_permission", "params": {}}',
      );
      expect(message, isA<RpcRequest>());
      expect((message as RpcRequest).id, 'perm_7a36');
    });

    test('a missing params member reads as empty', () {
      final message = RpcMessage.parse('{"jsonrpc": "2.0", "method": "session/update"}') as RpcNotification;
      expect(message.params, isEmpty);
    });

    test('a result response', () {
      final message = RpcMessage.parse('{"jsonrpc": "2.0", "id": 3, "result": {"cancelled": true}}');
      expect(message, isA<RpcResponse>());
      final response = message as RpcResponse;
      expect(response.id, 3);
      expect(response.error, isNull);
      expect(response.result, {'cancelled': true});
    });

    test('a null result is still a result', () {
      final response = RpcMessage.parse('{"jsonrpc": "2.0", "id": 4, "result": null}') as RpcResponse;
      expect(response.error, isNull);
      expect(response.result, isNull);
    });

    test('an error response carries code and message', () {
      final response =
          RpcMessage.parse(
                '{"jsonrpc": "2.0", "id": 2, "error": {"code": -32001, "message": "klasör izinli kökler dışında"}}',
              )
              as RpcResponse;
      expect(response.error!.code, RpcErrorCode.pathNotAllowed);
      expect(response.error!.message, contains('izinli'));
    });

    test('the parse error response has a null id', () {
      final response =
          RpcMessage.parse('{"jsonrpc": "2.0", "id": null, "error": {"code": -32700, "message": "invalid JSON"}}')
              as RpcResponse;
      expect(response.id, isNull);
      expect(response.error!.code, RpcErrorCode.parseError);
    });

    for (final (name, text) in [
      ('invalid JSON', '{oops'),
      ('not an object', '[1, 2]'),
      ('wrong version', '{"jsonrpc": "1.0", "id": 1, "result": {}}'),
      ('no version', '{"id": 1, "result": {}}'),
      ('neither request nor response', '{"jsonrpc": "2.0", "id": 1}'),
      ('params not an object', '{"jsonrpc": "2.0", "method": "x", "params": [1]}'),
      ('error without a code', '{"jsonrpc": "2.0", "id": 1, "error": {"message": "x"}}'),
    ]) {
      test('rejects $name', () {
        expect(() => RpcMessage.parse(text), throwsFormatException);
      });
    }
  });

  group('encoding', () {
    test('requests', () {
      expect(jsonDecode(encodeRequest(7, 'session/list', const {})), {
        'jsonrpc': '2.0',
        'id': 7,
        'method': 'session/list',
        'params': <String, Object?>{},
      });
    });

    test('results answer a request by its id', () {
      expect(jsonDecode(encodeResult('perm_1', {'ok': true})), {
        'jsonrpc': '2.0',
        'id': 'perm_1',
        'result': {'ok': true},
      });
    });

    test('errors', () {
      expect(jsonDecode(encodeError('x', RpcErrorCode.methodNotFound, 'nope')), {
        'jsonrpc': '2.0',
        'id': 'x',
        'error': {'code': -32601, 'message': 'nope'},
      });
    });
  });
}
