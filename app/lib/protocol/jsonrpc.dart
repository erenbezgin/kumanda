/// JSON-RPC 2.0 framing on the bridge WebSocket (bridge/SCHEMA.md §1 and §7).
library;

import 'dart:convert';

import 'json.dart';

const jsonRpcVersion = '2.0';

/// Error codes the bridge answers with (SCHEMA.md §7).
abstract final class RpcErrorCode {
  static const parseError = -32700;
  static const invalidRequest = -32600;
  static const methodNotFound = -32601;
  static const invalidParams = -32602;
  static const internalError = -32603;
  static const authRequired = -32000;
  static const pathNotAllowed = -32001;
  static const sessionNotFound = -32002;
  static const sessionBusy = -32003;
  static const agentStartFailed = -32004;
  static const ideNotAvailable = -32005;
  static const notARepository = -32006;
  static const gitFailed = -32007;
  static const featureDisabled = -32008;
  static const fileNotFound = -32009;
  static const fileChanged = -32010;
  static const fileBlocked = -32011;
  static const fileTooLarge = -32012;
  static const notText = -32013;
  static const fileOpFailed = -32014;
  static const terminalLocked = -32015;
  static const terminalNotFound = -32016;
  static const terminalFailed = -32017;
}

/// WebSocket close codes the bridge uses (SCHEMA.md §7).
abstract final class BridgeCloseCode {
  static const unauthorized = 4401;
  static const initializeTimeout = 4408;
  static const tooSlow = 1013;
}

/// The `error` member of a JSON-RPC response.
class RpcError {
  const RpcError(this.code, this.message, [this.data]);

  factory RpcError.fromJson(Object? value) {
    final json = asJson(value, 'error');
    return RpcError(reqInt(json, 'code'), optString(json, 'message') ?? '', json['data']);
  }

  final int code;
  final String message;
  final Object? data;
}

/// A request that failed with a JSON-RPC error.
class RpcException implements Exception {
  const RpcException(this.code, this.message, {this.method, this.data});

  final int code;
  final String message;
  final String? method;
  final Object? data;

  @override
  String toString() => 'RpcException($code${method == null ? '' : ' $method'}: $message)';
}

/// One text frame from the bridge.
sealed class RpcMessage {
  const RpcMessage();

  /// Parses a frame; throws [FormatException] when it is not a JSON-RPC 2.0 object.
  factory RpcMessage.parse(String text) {
    final Object? decoded;
    try {
      decoded = jsonDecode(text);
    } on FormatException {
      throw const FormatException('invalid JSON');
    }
    final json = asJson(decoded, 'message');
    if (json['jsonrpc'] != jsonRpcVersion) {
      throw const FormatException('not a JSON-RPC 2.0 message');
    }
    final method = json['method'];
    if (method is String) {
      final params = asJson(json['params'] ?? const <String, Object?>{}, 'params');
      final id = json['id'];
      return id == null ? RpcNotification(method, params) : RpcRequest(id, method, params);
    }
    if (json.containsKey('result') || json.containsKey('error')) {
      final error = json['error'];
      return RpcResponse(json['id'], json['result'], error == null ? null : RpcError.fromJson(error));
    }
    throw const FormatException('neither a request nor a response');
  }
}

/// A request from the bridge that expects an answer (`session/request_permission`).
final class RpcRequest extends RpcMessage {
  const RpcRequest(this.id, this.method, this.params);

  final Object id;
  final String method;
  final Json params;
}

/// A message without an id (`session/update`).
final class RpcNotification extends RpcMessage {
  const RpcNotification(this.method, this.params);

  final String method;
  final Json params;
}

/// The answer to one of our requests.
final class RpcResponse extends RpcMessage {
  const RpcResponse(this.id, this.result, this.error);

  final Object? id;
  final Object? result;
  final RpcError? error;
}

String encodeRequest(Object id, String method, Json params) =>
    jsonEncode({'jsonrpc': jsonRpcVersion, 'id': id, 'method': method, 'params': params});

String encodeNotification(String method, Json params) =>
    jsonEncode({'jsonrpc': jsonRpcVersion, 'method': method, 'params': params});

String encodeResult(Object id, Object? result) =>
    jsonEncode({'jsonrpc': jsonRpcVersion, 'id': id, 'result': result});

String encodeError(Object id, int code, String message) => jsonEncode({
  'jsonrpc': jsonRpcVersion,
  'id': id,
  'error': {'code': code, 'message': message},
});
