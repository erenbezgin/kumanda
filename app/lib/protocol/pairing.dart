/// Where the bridge can be reached and the token to authenticate with.
///
/// The bridge's pairing QR code holds `http://<host>:<port>/#token=<token>`,
/// or with Tailscale `https://<machine>.<tailnet>.ts.net/#token=<token>&addr=<local address>`
/// (bridge/SCHEMA.md §2). The token rides in the #fragment, which browsers
/// never send to a server; the app only reads it locally.
///
/// A pairing keeps every address of one bridge, in the order to try them:
/// the Tailscale (wss) address first, then the local one.
library;

import 'json.dart';

/// One way to reach the bridge.
class BridgeAddress {
  const BridgeAddress({required this.host, required this.port, this.secure = false});

  /// Reads `host`, `host:port`, `[::1]:port` or a URL such as `http://host:port/`,
  /// `https://host/` or `ws://host:port/ws`. Throws [FormatException].
  factory BridgeAddress.parse(String text) => BridgeAddress.fromUri(addressUri(text));

  factory BridgeAddress.fromUri(Uri uri) {
    final secure = uri.scheme == 'https' || uri.scheme == 'wss';
    // Plain addresses default to the bridge's port; https to 443 (tailscale serve).
    final port = uri.hasPort ? uri.port : (secure ? 443 : defaultPort);
    if (port < 1 || port > 65535) throw const FormatException('invalid port');
    return BridgeAddress(host: uri.host, port: port, secure: secure);
  }

  factory BridgeAddress.fromJson(Json json) => BridgeAddress(
    host: reqString(json, 'host'),
    port: reqInt(json, 'port'),
    secure: optBool(json, 'secure') ?? false,
  );

  static const defaultPort = 8765;
  static const _schemes = {'http', 'https', 'ws', 'wss'};

  final String host;
  final int port;

  /// wss with full certificate verification (see transport.dart).
  final bool secure;

  static Uri addressUri(String address) {
    var text = address.trim();
    if (text.isEmpty) throw const FormatException('empty address');
    if (!text.contains('://')) text = 'http://$text';
    final uri = Uri.tryParse(text);
    if (uri == null || !_schemes.contains(uri.scheme) || uri.host.isEmpty) {
      throw const FormatException('invalid address');
    }
    return uri;
  }

  Uri get webSocketUri => secure && port == 443
      ? Uri(scheme: 'wss', host: host, path: '/ws')
      : Uri(scheme: secure ? 'wss' : 'ws', host: host, port: port, path: '/ws');

  /// For display: `host:port`, IPv6 hosts in brackets, `https://host` for the default https port.
  String get label {
    final h = host.contains(':') ? '[$host]' : host;
    if (secure) return port == 443 ? 'https://$h' : 'https://$h:$port';
    return '$h:$port';
  }

  /// A MagicDNS name or an address in Tailscale's ranges (100.64.0.0/10, fd7a:115c:a1e0::/48).
  bool get isTailscale {
    final h = host.toLowerCase();
    if (h.endsWith('.ts.net')) return true;
    if (h.startsWith('fd7a:115c:a1e0:')) return true;
    final parts = h.split('.');
    if (parts.length != 4) return false;
    final a = int.tryParse(parts[0]), b = int.tryParse(parts[1]);
    return a == 100 && b != null && b >= 64 && b <= 127;
  }

  Json toJson() => {'host': host, 'port': port, 'secure': secure};

  @override
  bool operator ==(Object other) =>
      other is BridgeAddress && other.host.toLowerCase() == host.toLowerCase() && other.port == port &&
      other.secure == secure;

  @override
  int get hashCode => Object.hash(host.toLowerCase(), port, secure);

  @override
  String toString() => 'BridgeAddress($label)';
}

class Pairing {
  const Pairing({required this.addresses, required this.token});

  /// Reads the URL in the bridge's QR code. Throws [FormatException] for anything else.
  factory Pairing.fromPairingUrl(String text) {
    final uri = Uri.tryParse(text.trim());
    if (uri == null || !BridgeAddress._schemes.contains(uri.scheme) || uri.host.isEmpty) {
      throw const FormatException('not a kumanda pairing URL');
    }
    final fragment = _fragment(uri.fragment);
    final token = _token(fragment);
    if (token == null) throw const FormatException('the pairing URL has no #token=');
    final addresses = [
      BridgeAddress.fromUri(uri),
      for (final extra in fragment['addr'] ?? const <String>[]) BridgeAddress.parse(extra),
    ];
    return Pairing._checked(addresses, token);
  }

  /// Builds a pairing from a typed address and token.
  ///
  /// The address may be anything [BridgeAddress.parse] reads. A full pairing
  /// URL pasted into the address also works (with all its addresses); then
  /// [token] may be empty.
  factory Pairing.fromAddress(String address, String token) {
    final uri = BridgeAddress.addressUri(address);
    final fragment = _fragment(uri.fragment);
    final typed = token.trim();
    final addresses = [
      BridgeAddress.fromUri(uri),
      for (final extra in fragment['addr'] ?? const <String>[]) BridgeAddress.parse(extra),
    ];
    return Pairing._checked(addresses, typed.isNotEmpty ? typed : _token(fragment) ?? '');
  }

  /// Whether [address] alone is usable, and whether it carries its own token.
  static ({bool valid, bool hasToken}) checkAddress(String address) {
    try {
      final uri = BridgeAddress.addressUri(address);
      BridgeAddress.fromUri(uri);
      return (valid: true, hasToken: _token(_fragment(uri.fragment)) != null);
    } on FormatException {
      return (valid: false, hasToken: false);
    }
  }

  factory Pairing._checked(List<BridgeAddress> addresses, String token) {
    if (!looksLikeToken(token)) throw const FormatException('invalid token');
    final unique = <BridgeAddress>[];
    for (final address in addresses) {
      if (!unique.contains(address)) unique.add(address);
    }
    return Pairing(addresses: List.unmodifiable(unique), token: token);
  }

  /// Reads both the current form and the single-address form older versions saved.
  factory Pairing.fromJson(Json json) {
    final list = json['addresses'];
    final addresses = list is List
        ? [for (final item in list) BridgeAddress.fromJson(asJson(item, 'address'))]
        : [BridgeAddress.fromJson(json)];
    if (addresses.isEmpty) throw const FormatException('pairing without an address');
    return Pairing(addresses: List.unmodifiable(addresses), token: reqString(json, 'token'));
  }

  static final _tokenPattern = RegExp(r'^[A-Za-z0-9_-]{32,1024}$');

  /// In the order to try: the Tailscale address first, then the local one.
  final List<BridgeAddress> addresses;
  final String token;

  BridgeAddress get primary => addresses.first;

  bool get hasTailscale => addresses.any((a) => a.isTailscale);

  /// Same rule as the bridge: at least 32 URL-safe base64 characters.
  static bool looksLikeToken(String token) => _tokenPattern.hasMatch(token);

  static Map<String, List<String>> _fragment(String fragment) {
    if (fragment.isEmpty) return const {};
    try {
      return Uri(query: fragment).queryParametersAll;
    } on FormatException {
      return const {};
    } on ArgumentError {
      return const {};
    }
  }

  static String? _token(Map<String, List<String>> fragment) {
    final values = fragment['token'];
    final token = values == null || values.isEmpty ? null : values.last;
    return token == null || token.isEmpty ? null : token;
  }

  Json toJson() => {'addresses': [for (final a in addresses) a.toJson()], 'token': token};

  @override
  bool operator ==(Object other) =>
      other is Pairing && other.token == token && _sameList(other.addresses, addresses);

  static bool _sameList(List<BridgeAddress> a, List<BridgeAddress> b) {
    if (a.length != b.length) return false;
    for (var i = 0; i < a.length; i++) {
      if (a[i] != b[i]) return false;
    }
    return true;
  }

  @override
  int get hashCode => Object.hash(token, Object.hashAll(addresses));

  @override
  String toString() => 'Pairing(${addresses.map((a) => a.label).join(', ')})'; // never print the token
}
