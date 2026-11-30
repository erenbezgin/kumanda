import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/pairing.dart';

const token = 'Zm9vYmFyYmF6cXV4LTAxMjM0NTY3ODktYWJjZGVmZ2hp'; // 44 URL-safe characters

void main() {
  group('pairing QR code', () {
    test('reads host, port and the token from the #fragment', () {
      final pairing = Pairing.fromPairingUrl('http://127.0.0.1:8765/#token=$token');
      expect(pairing.addresses, hasLength(1));
      expect(pairing.primary.host, '127.0.0.1');
      expect(pairing.primary.port, 8765);
      expect(pairing.token, token);
      expect(pairing.primary.secure, isFalse);
      expect(pairing.primary.webSocketUri.toString(), 'ws://127.0.0.1:8765/ws');
      expect(pairing.primary.label, '127.0.0.1:8765');
      expect(pairing.hasTailscale, isFalse);
    });

    test('LAN and IPv6 hosts', () {
      expect(Pairing.fromPairingUrl('http://192.168.1.20:9000/#token=$token').primary.label, '192.168.1.20:9000');
      final v6 = Pairing.fromPairingUrl('http://[::1]:8765/#token=$token');
      expect(v6.primary.host, '::1');
      expect(v6.primary.label, '[::1]:8765');
      expect(v6.primary.webSocketUri.toString(), 'ws://[::1]:8765/ws');
    });

    test('https becomes wss', () {
      final pairing = Pairing.fromPairingUrl('https://bridge.example:8443/#token=$token');
      expect(pairing.primary.webSocketUri.toString(), 'wss://bridge.example:8443/ws');
    });

    test('Tailscale QR: the wss address first, then the local one', () {
      final pairing = Pairing.fromPairingUrl(
        'https://masaustu.tail1234.ts.net/#token=$token&addr=http%3A%2F%2F127.0.0.1%3A8765%2F',
      );
      expect(pairing.addresses.map((a) => a.webSocketUri.toString()), [
        'wss://masaustu.tail1234.ts.net/ws',
        'ws://127.0.0.1:8765/ws',
      ]);
      expect(pairing.primary.port, 443);
      expect(pairing.primary.label, 'https://masaustu.tail1234.ts.net');
      expect(pairing.primary.isTailscale, isTrue);
      expect(pairing.addresses[1].isTailscale, isFalse);
      expect(pairing.hasTailscale, isTrue);
    });

    test('the addresses are read unencoded too, and duplicates dropped', () {
      final pairing = Pairing.fromPairingUrl(
        'https://pc.tail1.ts.net:8443/#token=$token&addr=http://127.0.0.1:8765/&addr=127.0.0.1:8765&addr=192.168.1.5',
      );
      expect(pairing.addresses.map((a) => a.label), ['https://pc.tail1.ts.net:8443', '127.0.0.1:8765', '192.168.1.5:8765']);
    });

    test('a bad extra address spoils the code', () {
      expect(() => Pairing.fromPairingUrl('https://pc.tail1.ts.net/#token=$token&addr=ftp://x'), throwsFormatException);
    });

    test('Tailscale addresses are recognised', () {
      for (final host in ['pc.tail1234.ts.net', '100.64.0.1', '100.127.255.254', 'fd7a:115c:a1e0::5']) {
        expect(BridgeAddress(host: host, port: 1).isTailscale, isTrue, reason: host);
      }
      for (final host in ['127.0.0.1', '100.63.0.1', '100.128.0.1', '192.168.1.5', 'ts.net.example.com']) {
        expect(BridgeAddress(host: host, port: 1).isTailscale, isFalse, reason: host);
      }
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
      expect(pairing.primary.webSocketUri.toString(), 'ws://127.0.0.1:8765/ws');
      expect(pairing.token, token);
    });

    test('the port defaults to 8765', () {
      expect(Pairing.fromAddress('localhost', token).primary.port, 8765);
      expect(Pairing.fromAddress('http://10.0.0.2', token).primary.port, 8765);
      expect(Pairing.fromAddress('https://pc.tail1.ts.net', token).primary.port, 443);
    });

    test('URLs, including the WebSocket URL itself', () {
      expect(Pairing.fromAddress('http://100.64.0.7:8765/', token).primary.label, '100.64.0.7:8765');
      expect(Pairing.fromAddress('ws://100.64.0.7:8765/ws', token).primary.label, '100.64.0.7:8765');
      expect(Pairing.fromAddress('[::1]:9999', token).primary.label, '[::1]:9999');
    });

    test('a pasted pairing URL brings its own token', () {
      final pairing = Pairing.fromAddress('http://127.0.0.1:8765/#token=$token', '');
      expect(pairing.token, token);
      final both = Pairing.fromAddress('https://pc.tail1.ts.net/#token=$token&addr=127.0.0.1:8765', '');
      expect(both.addresses, hasLength(2));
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
    final both = Pairing.fromPairingUrl('https://pc.tail1.ts.net/#token=$token&addr=127.0.0.1:8765');
    expect(Pairing.fromJson(both.toJson()), both);
    expect(Pairing.fromJson(both.toJson()).addresses.first.secure, isTrue);
    expect(both, isNot(Pairing(addresses: both.addresses.reversed.toList(), token: token)));
    expect(
      Pairing.fromAddress('127.0.0.1:8765', token),
      isNot(Pairing.fromAddress('127.0.0.1:8766', token)),
    );
  });

  test('a pairing saved by the previous version (one address) still loads', () {
    final old = Pairing.fromJson({'host': '127.0.0.1', 'port': 8765, 'token': token, 'secure': false});
    expect(old.addresses, [const BridgeAddress(host: '127.0.0.1', port: 8765)]);
    expect(old.token, token);
  });
}
