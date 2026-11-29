/// Where the bridge listens and the token to authenticate with.
///
/// The bridge's pairing QR code holds `http://<host>:<port>/#token=<token>`
/// (bridge/SCHEMA.md §2). The token rides in the #fragment, which browsers
/// never send to a server; the app only reads it locally.
library;

import 'json.dart';

class Pairing {
  const Pairing({required this.host, required this.port, required this.token, this.secure = false});

  /// Reads the URL in the bridge's QR code. Throws [FormatException] for anything else.
  factory Pairing.fromPairingUrl(String text) {
    final uri = Uri.tryParse(text.trim());
    if (uri == null || !_schemes.contains(uri.scheme) || uri.host.isEmpty) {
      throw const FormatException('not a kumanda pairing URL');
    }
    final token = _tokenFromFragment(uri.fragment);
    if (token == null) throw const FormatException('the pairing URL has no #token=');
    return Pairing._checked(uri, token);
  }

  /// Builds a pairing from a typed address and token.
  ///
  /// The address may be `host`, `host:port`, `[::1]:port` or a URL such as
  /// `http://host:port/` or `ws://host:port/ws`. A full pairing URL pasted into
  /// the address also works; then [token] may be empty.
  factory Pairing.fromAddress(String address, String token) {
    final uri = _addressUri(address);
    final typed = token.trim();
    return Pairing._checked(uri, typed.isNotEmpty ? typed : _tokenFromFragment(uri.fragment) ?? '');
  }

  /// Whether [address] alone is usable, and whether it carries its own token.
  static ({bool valid, bool hasToken}) checkAddress(String address) {
    try {
      final uri = _addressUri(address);
      final port = uri.hasPort ? uri.port : defaultPort;
      return (valid: port >= 1 && port <= 65535, hasToken: _tokenFromFragment(uri.fragment) != null);
    } on FormatException {
      return (valid: false, hasToken: false);
    }
  }

  static Uri _addressUri(String address) {
    var text = address.trim();
    if (text.isEmpty) throw const FormatException('empty address');
    if (!text.contains('://')) text = 'http://$text';
    final uri = Uri.tryParse(text);
    if (uri == null || !_schemes.contains(uri.scheme) || uri.host.isEmpty) {
      throw const FormatException('invalid address');
    }
    return uri;
  }

  factory Pairing._checked(Uri uri, String token) {
    if (!looksLikeToken(token)) throw const FormatException('invalid token');
    final port = uri.hasPort ? uri.port : defaultPort;
    if (port < 1 || port > 65535) throw const FormatException('invalid port');
    return Pairing(
      host: uri.host,
      port: port,
      token: token,
      secure: uri.scheme == 'https' || uri.scheme == 'wss',
    );
  }

  factory Pairing.fromJson(Json json) => Pairing(
    host: reqString(json, 'host'),
    port: reqInt(json, 'port'),
    token: reqString(json, 'token'),
    secure: optBool(json, 'secure') ?? false,
  );

  static const defaultPort = 8765;
  static const _schemes = {'http', 'https', 'ws', 'wss'};
  static final _tokenPattern = RegExp(r'^[A-Za-z0-9_-]{32,1024}$');

  final String host;
  final int port;
  final String token;
  final bool secure;

  /// Same rule as the bridge: at least 32 URL-safe base64 characters.
  static bool looksLikeToken(String token) => _tokenPattern.hasMatch(token);

  static String? _tokenFromFragment(String fragment) {
    if (fragment.isEmpty) return null;
    try {
      final token = Uri.splitQueryString(fragment)['token'];
      return token == null || token.isEmpty ? null : token;
    } on ArgumentError {
      return null;
    }
  }

  Uri get webSocketUri => Uri(scheme: secure ? 'wss' : 'ws', host: host, port: port, path: '/ws');

  /// `host:port` for display, with IPv6 hosts in brackets.
  String get address => '${host.contains(':') ? '[$host]' : host}:$port';

  Json toJson() => {'host': host, 'port': port, 'token': token, 'secure': secure};

  @override
  bool operator ==(Object other) =>
      other is Pairing &&
      other.host == host &&
      other.port == port &&
      other.token == token &&
      other.secure == secure;

  @override
  int get hashCode => Object.hash(host, port, token, secure);

  @override
  String toString() => 'Pairing($address)'; // never print the token
}
