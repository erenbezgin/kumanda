/// Platform interface and Android MethodChannel implementation for the
/// non-exportable terminal unlock key (Android Keystore + BiometricPrompt).
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import '../l10n/strings.dart';

enum TerminalKeyErrorKind {
  unsupported,
  notPaired,
  invalidated,
  noScreenLock,
  cancelled,
  busy,
  authFailed,
  failed,
}

class TerminalKeyException implements Exception {
  const TerminalKeyException(this.kind, this.message);

  final TerminalKeyErrorKind kind;
  final String message;

  @override
  String toString() => 'TerminalKeyException(${kind.name}: $message)';
}

abstract interface class TerminalKeyPlatform {
  /// Fires when Android broadcasts `ACTION_SCREEN_OFF`.
  Stream<void> get screenOff;

  Future<bool> isSupported();
  Future<bool> hasKey();
  Future<void> importKey(Uint8List key);
  Future<void> deleteKey();

  /// Prompts the user for biometric or device credential and signs [message]
  /// with the Keystore HMAC-SHA256 key.
  Future<Uint8List> sign(Uint8List message, {String? title, String? subtitle});

  void dispose();
}

class MethodChannelTerminalKeyPlatform implements TerminalKeyPlatform {
  MethodChannelTerminalKeyPlatform() {
    if (_isAndroid) {
      try {
        _channel.setMethodCallHandler(_handleCall);
      } catch (_) {
        // Headless unit tests may instantiate providers without a Flutter binding.
      }
    }
  }

  static const _channel = MethodChannel('io.github.erenbezgin.kumanda/terminal_key');

  bool get _isAndroid => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  final _screenOff = StreamController<void>.broadcast();
  bool _disposed = false;

  @override
  Stream<void> get screenOff => _screenOff.stream;

  Future<dynamic> _handleCall(MethodCall call) async {
    if (_disposed) return;
    if (call.method == 'onScreenOff') {
      _screenOff.add(null);
    }
  }

  TerminalKeyException _mapError(PlatformException e) {
    final kind = switch (e.code) {
      'unsupported' => TerminalKeyErrorKind.unsupported,
      'no_key' => TerminalKeyErrorKind.notPaired,
      'key_invalidated' => TerminalKeyErrorKind.invalidated,
      'no_screen_lock' => TerminalKeyErrorKind.noScreenLock,
      'cancelled' => TerminalKeyErrorKind.cancelled,
      'busy' => TerminalKeyErrorKind.busy,
      'auth_error' || 'auth_failed' || 'unavailable' => TerminalKeyErrorKind.authFailed,
      _ => TerminalKeyErrorKind.failed,
    };
    final message = switch (kind) {
      TerminalKeyErrorKind.unsupported => S.terminalNeedsAndroid11,
      TerminalKeyErrorKind.invalidated => S.terminalKeyInvalidated,
      TerminalKeyErrorKind.notPaired => S.terminalNotPairedBody,
      TerminalKeyErrorKind.noScreenLock => S.terminalNoScreenLock,
      TerminalKeyErrorKind.cancelled => S.terminalAuthCancelled,
      TerminalKeyErrorKind.busy => S.terminalAuthBusy,
      _ => e.message?.isNotEmpty == true ? e.message! : S.terminalKeyError,
    };
    return TerminalKeyException(kind, message);
  }

  @override
  Future<bool> isSupported() async {
    if (!_isAndroid || _disposed) return false;
    try {
      return (await _channel.invokeMethod<bool>('isSupported')) ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  @override
  Future<bool> hasKey() async {
    if (!_isAndroid || _disposed) return false;
    try {
      return (await _channel.invokeMethod<bool>('hasKey')) ?? false;
    } on MissingPluginException {
      return false;
    } on PlatformException {
      return false;
    }
  }

  @override
  Future<void> importKey(Uint8List key) async {
    if (!_isAndroid) {
      throw const TerminalKeyException(TerminalKeyErrorKind.unsupported, S.terminalNeedsAndroid11);
    }
    try {
      await _channel.invokeMethod<void>('importKey', {'key': key});
    } on MissingPluginException {
      throw const TerminalKeyException(TerminalKeyErrorKind.unsupported, S.terminalNeedsAndroid11);
    } on PlatformException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  Future<void> deleteKey() async {
    if (!_isAndroid || _disposed) return;
    try {
      await _channel.invokeMethod<void>('deleteKey');
    } on MissingPluginException {
      return;
    } on PlatformException {
      return;
    }
  }

  @override
  Future<Uint8List> sign(Uint8List message, {String? title, String? subtitle}) async {
    if (!_isAndroid) {
      throw const TerminalKeyException(TerminalKeyErrorKind.unsupported, S.terminalNeedsAndroid11);
    }
    try {
      final mac = await _channel.invokeMethod<Uint8List>('sign', {
        'message': message,
        'title': ?title,
        'subtitle': ?subtitle,
      });
      if (mac == null || mac.isEmpty) {
        throw const TerminalKeyException(TerminalKeyErrorKind.authFailed, S.terminalKeyError);
      }
      return mac;
    } on MissingPluginException {
      throw const TerminalKeyException(TerminalKeyErrorKind.unsupported, S.terminalNeedsAndroid11);
    } on PlatformException catch (e) {
      throw _mapError(e);
    }
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    if (_isAndroid) {
      try {
        _channel.setMethodCallHandler(null);
      } catch (_) {
        // No Flutter binding, see the constructor.
      }
    }
    unawaited(_screenOff.close());
  }
}
