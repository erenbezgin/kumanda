/// The WebSocket under the protocol, behind an interface so tests can fake it.
library;

import 'dart:async';
import 'dart:io';

/// One open WebSocket connection carrying text frames.
abstract interface class BridgeSocket {
  /// Incoming text frames. Done when the connection closes.
  Stream<String> get messages;

  void send(String text);

  Future<void> close([int? code, String? reason]);

  /// Close code from the server, once [messages] is done.
  int? get closeCode;
}

typedef SocketConnector = Future<BridgeSocket> Function(Uri uri);

/// Connects with dart:io. Pings keep the connection honest: if the bridge
/// (or the USB/adb tunnel) stops answering, the socket closes and the client
/// reconnects instead of waiting forever.
///
/// wss (the Tailscale address) is verified in full against the phone's trusted
/// certificate authorities: there is deliberately no `badCertificateCallback`,
/// so a certificate the phone does not trust is refused (transport_test.dart).
Future<BridgeSocket> connectIoSocket(
  Uri uri, {
  Duration timeout = const Duration(seconds: 10),
  Duration pingInterval = const Duration(seconds: 15),
}) async {
  final client = HttpClient()..connectionTimeout = timeout;
  final WebSocket socket;
  try {
    socket = await WebSocket.connect(uri.toString(), customClient: client).timeout(timeout);
  } catch (_) {
    client.close(force: true); // also abandons a handshake still in flight after a timeout
    rethrow;
  }
  client.close(); // the upgraded socket no longer belongs to the client
  socket.pingInterval = pingInterval;
  return _IoBridgeSocket(socket);
}

class _IoBridgeSocket implements BridgeSocket {
  _IoBridgeSocket(this._socket);

  final WebSocket _socket;

  @override
  Stream<String> get messages => _socket.where((frame) => frame is String).cast<String>();

  @override
  void send(String text) => _socket.add(text);

  @override
  Future<void> close([int? code, String? reason]) => _socket.close(code, reason);

  @override
  int? get closeCode => _socket.closeCode;
}
