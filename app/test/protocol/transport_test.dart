/// wss connections verify the bridge's certificate fully: a certificate the
/// phone does not trust is refused, with no way around it in the app.
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/transport.dart';

// A throwaway self-signed certificate for localhost, made only for this test.
const _cert = '''
-----BEGIN CERTIFICATE-----
MIIBmzCCAUGgAwIBAgIUHYPx2Ts24n/su5IekN0RzHHuidEwCgYIKoZIzj0EAwIw
FDESMBAGA1UEAwwJbG9jYWxob3N0MCAXDTI2MTEzMDEyMTYyOFoYDzIxMjYxMTA2
MTIxNjI4WjAUMRIwEAYDVQQDDAlsb2NhbGhvc3QwWTATBgcqhkjOPQIBBggqhkjO
PQMBBwNCAAQxsrv+wD0MzyT26a/xtRodWypCmzcMybBLIwOchyNx3cYLg5A20JtQ
5yRZSLAlYMJZJjTXGuJRUNomJ7jDK2f+o28wbTAdBgNVHQ4EFgQUSeFXI6frvWcU
EilLII6F55H54f0wHwYDVR0jBBgwFoAUSeFXI6frvWcUEilLII6F55H54f0wDwYD
VR0TAQH/BAUwAwEB/zAaBgNVHREEEzARgglsb2NhbGhvc3SHBH8AAAEwCgYIKoZI
zj0EAwIDSAAwRQIgZ63sefd6YMDg6lIgf3RSFoOQLqt8eztaKze5gmVEViMCIQDo
wm+S9NSkWP+OH50Nph/VbKgIs4YhSqrhc9VZ8weHXw==
-----END CERTIFICATE-----
''';

const _key = '''
-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgPKLrAm6EEHWQSr7/
zecOho23DYpBUOo6aCdj/ShXjn+hRANCAAQxsrv+wD0MzyT26a/xtRodWypCmzcM
ybBLIwOchyNx3cYLg5A20JtQ5yRZSLAlYMJZJjTXGuJRUNomJ7jDK2f+
-----END PRIVATE KEY-----
''';

void main() {
  late HttpServer server;
  late Uri uri;

  setUp(() async {
    final context = SecurityContext()
      ..useCertificateChainBytes(utf8.encode(_cert))
      ..usePrivateKeyBytes(utf8.encode(_key));
    server = await HttpServer.bindSecure(InternetAddress.loopbackIPv4, 0, context);
    server.listen((request) async {
      final socket = await WebSocketTransformer.upgrade(request);
      socket.listen(socket.add); // echo
    });
    uri = Uri.parse('wss://localhost:${server.port}/ws');
  });

  tearDown(() => server.close(force: true));

  test('the test server itself works for a client that trusts its certificate', () async {
    final trusting = HttpClient(context: SecurityContext()..setTrustedCertificatesBytes(utf8.encode(_cert)));
    final socket = await WebSocket.connect(uri.toString(), customClient: trusting);
    socket.add('merhaba');
    expect(await socket.first, 'merhaba');
    await socket.close();
  });

  test('the app refuses a certificate it does not trust', () async {
    await expectLater(connectIoSocket(uri, timeout: const Duration(seconds: 5)), throwsA(isA<HandshakeException>()));
  });
}
