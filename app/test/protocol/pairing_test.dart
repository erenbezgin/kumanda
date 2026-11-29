import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/pairing.dart';

const token = 'Zm9vYmFyYmF6cXV4LTAxMjM0NTY3ODktYWJjZGVmZ2hp'; // 44 URL-safe characters

void main() {
  group('pairing QR code', () {
    test('reads host, port and the token from the #fragment', () {
      final pairing = Pairing.fromPairingUrl('http://127.0.0.1:8765/#token=$token');
      expect(pairing.host, '127.0.0.1');
      expect(pairing.port, 8765);
      expect(pairing.token, token);
      expect(pairing.secure, isFalse);
      expect(pairing.webSocketUri.toString(), 'ws://127.0.0.1:8765/ws');
      expect(pairing.address, '127.0.0.1:8765');
    });

    test('LAN and IPv6 hosts', () {
      expect(Pairing.fromPairingUrl('http://192.168.1.20:9000/#token=$token').address, '192.168.1.20:9000');
      final v6 = Pairing.fromPairingUrl('http://[::1]:8765/#token=$token');
      expect(v6.host, '::1');
      expect(v6.address, '[::1]:8765');
      expect(v6.webSocketUri.toString(), 'ws://[::1]:8765/ws');
    });

    test('https becomes wss', () {
      final pairing = Pairing.fromPairingUrl('https://bridge.example:8443/#token=$token');
      expect(pairing.webSocketUri.toString(), 'wss://bridge.example:8443/ws');
    });

    for (final (name, text) in [
      ('no token', 'http://127.0.0.1:8765/'),
      ('empty token', 'http://127.0.0.1:8765/#token='),
      ('token in the query', 'http://127.0.0.1:8765/?token=$token'),
      ('short token', 'http://127.0.0.1:8765/#token=abc'),
      ('token with spaces', 'http://127.0.0.1:8765/#token=${token.substring(0, 20)}%20${token.substring(20)}'),
      ('another scheme', 'kumanda://127.0.0.1:8765/#token=$token'),
      ('plain text', 'merhaba dünya'),
      ('a web page', 'https://example.com/'),
    ]) {
      test('rejects $name', () {
        expect(() => Pairing.fromPairingUrl(text), throwsFormatException);
      });
    }
  });

  group('typed address', () {
    test('host:port', () {
      final pairing = Pairing.fromAddress(' 127.0.0.1:8765 ', ' $token ');
      expect(pairing.webSocketUri.toString(), 'ws://127.0.0.1:8765/ws');
      expect(pairing.token, token);
    });

    test('the port defaults to 8765', () {
      expect(Pairing.fromAddress('localhost', token).port, 8765);
      expect(Pairing.fromAddress('http://10.0.0.2', token).port, 8765);
    });

    test('URLs, including the WebSocket URL itself', () {
      expect(Pairing.fromAddress('http://100.64.0.7:8765/', token).address, '100.64.0.7:8765');
      expect(Pairing.fromAddress('ws://100.64.0.7:8765/ws', token).address, '100.64.0.7:8765');
      expect(Pairing.fromAddress('[::1]:9999', token).address, '[::1]:9999');
    });

    test('a pasted pairing URL brings its own token', () {
      final pairing = Pairing.fromAddress('http://127.0.0.1:8765/#token=$token', '');
      expect(pairing.token, token);
    });

    test('the address can be checked on its own', () {
      expect(Pairing.checkAddress('127.0.0.1:8765'), (valid: true, hasToken: false));
      expect(Pairing.checkAddress('http://127.0.0.1:8765/#token=$token'), (valid: true, hasToken: true));
      expect(Pairing.checkAddress('127.0.0.1:0'), (valid: false, hasToken: false));
      expect(Pairing.checkAddress('ftp://x'), (valid: false, hasToken: false));
      expect(Pairing.checkAddress(''), (valid: false, hasToken: false));
    });

    test('rejects a bad address or token', () {
      expect(() => Pairing.fromAddress('', token), throwsFormatException);
      expect(() => Pairing.fromAddress('127.0.0.1:8765', ''), throwsFormatException);
      expect(() => Pairing.fromAddress('127.0.0.1:8765', 'kısa'), throwsFormatException);
      expect(() => Pairing.fromAddress('ftp://127.0.0.1', token), throwsFormatException);
      expect(() => Pairing.fromAddress('127.0.0.1:99999', token), throwsFormatException);
    });
  });

  test('storage round trip, equality, and no token in toString', () {
    final pairing = Pairing.fromPairingUrl('http://127.0.0.1:8765/#token=$token');
    expect(Pairing.fromJson(pairing.toJson()), pairing);
    expect(pairing.toString(), isNot(contains(token)));
    expect(
      Pairing.fromAddress('127.0.0.1:8765', token),
      isNot(Pairing.fromAddress('127.0.0.1:8766', token)),
    );
  });
}
