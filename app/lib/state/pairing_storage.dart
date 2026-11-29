/// Keeps the pairing (bridge address and token) on the phone.
///
/// The token is a password to the bridge, so it lives in the Android
/// Keystore-backed flutter_secure_storage, never in plain preferences.
library;

import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../protocol/json.dart';
import '../protocol/pairing.dart';

abstract interface class PairingStorage {
  Future<Pairing?> read();
  Future<void> write(Pairing pairing);
  Future<void> delete();
}

class SecurePairingStorage implements PairingStorage {
  const SecurePairingStorage([this._storage = const FlutterSecureStorage()]);

  static const _key = 'kumanda.pairing';

  final FlutterSecureStorage _storage;

  @override
  Future<Pairing?> read() async {
    final text = await _storage.read(key: _key);
    if (text == null) return null;
    try {
      return Pairing.fromJson(asJson(jsonDecode(text), 'pairing'));
    } on FormatException {
      return null; // unreadable: pair again
    }
  }

  @override
  Future<void> write(Pairing pairing) => _storage.write(key: _key, value: jsonEncode(pairing.toJson()));

  @override
  Future<void> delete() => _storage.delete(key: _key);
}

/// For tests.
class MemoryPairingStorage implements PairingStorage {
  MemoryPairingStorage([this.pairing]);

  Pairing? pairing;

  @override
  Future<Pairing?> read() async => pairing;

  @override
  Future<void> write(Pairing pairing) async => this.pairing = pairing;

  @override
  Future<void> delete() async => pairing = null;
}
