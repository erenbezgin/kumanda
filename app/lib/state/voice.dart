/// Hearing and speaking with the phone's own services.
///
/// One thing at a time: listening stops any speaking, so the phone never
/// hears itself. What was heard is only text for the user to send; nothing in
/// the app lets a voice answer an approval.
library;

import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';

enum VoiceProblem { unavailable, denied, network, nothing, failed, hidden }

abstract interface class VoicePlatform {
  Future<bool> available();
  Future<bool> requestMicrophone();
  Future<void> listen(int id, String language);

  /// Ends listening; what was heard so far still arrives.
  Future<void> stopListening();
  Future<void> cancelListening();
  Future<void> speak(int id, List<String> parts, String language);
  Future<void> stopSpeaking();

  set onPartial(void Function(int id, String text)? handler);
  set onHeard(void Function(int id, String text)? handler);
  set onListenError(void Function(int id, String reason)? handler);
  set onSpoken(void Function(int id)? handler);
}

class MethodChannelVoicePlatform implements VoicePlatform {
  MethodChannelVoicePlatform([this._channel = const MethodChannel('kumanda/voice')]) {
    _channel.setMethodCallHandler(_onCall);
  }

  final MethodChannel _channel;

  @override
  void Function(int id, String text)? onPartial;
  @override
  void Function(int id, String text)? onHeard;
  @override
  void Function(int id, String reason)? onListenError;
  @override
  void Function(int id)? onSpoken;

  Future<void> _onCall(MethodCall call) async {
    final args = (call.arguments as Map?)?.cast<String, Object?>() ?? const {};
    final id = args['id'];
    if (id is! int) return;
    final text = args['text'] is String ? args['text']! as String : '';
    switch (call.method) {
      case 'partial':
        onPartial?.call(id, text);
      case 'heard':
        onHeard?.call(id, text);
      case 'listenError':
        onListenError?.call(id, '${args['reason']}');
      case 'spoken':
        onSpoken?.call(id);
    }
  }

  @override
  Future<bool> available() async => await _channel.invokeMethod<bool>('available') ?? false;
  @override
  Future<bool> requestMicrophone() async => await _channel.invokeMethod<bool>('requestMicrophone') ?? false;
  @override
  Future<void> listen(int id, String language) => _channel.invokeMethod('listen', {'id': id, 'language': language});
  @override
  Future<void> stopListening() => _channel.invokeMethod('stopListening');
  @override
  Future<void> cancelListening() => _channel.invokeMethod('cancelListening');
  @override
  Future<void> speak(int id, List<String> parts, String language) =>
      _channel.invokeMethod('speak', {'id': id, 'parts': parts, 'language': language});
  @override
  Future<void> stopSpeaking() => _channel.invokeMethod('stopSpeaking');
}

final voicePlatformProvider = Provider<VoicePlatform>((ref) => MethodChannelVoicePlatform());

class VoiceState {
  const VoiceState({this.listening = false, this.speaking, this.partial = ''});

  final bool listening;

  /// What is being read aloud (the key given to [VoiceController.speak]), or null.
  final Object? speaking;

  /// Heard so far.
  final String partial;
}

final voiceProvider = NotifierProvider<VoiceController, VoiceState>(VoiceController.new);

class VoiceController extends Notifier<VoiceState> {
  late VoicePlatform _platform;
  int _id = 0;
  void Function(String text)? _onHeard;
  void Function(VoiceProblem problem)? _onProblem;
  void Function()? _onSpoken;

  @override
  VoiceState build() {
    _platform = ref.watch(voicePlatformProvider);
    _platform
      ..onPartial = (id, text) {
        if (id == _id && state.listening) state = VoiceState(listening: true, partial: text);
      }
      ..onHeard = (id, text) {
        if (id != _id || !state.listening) return;
        final said = text.trim().isEmpty ? state.partial.trim() : text.trim();
        said.isEmpty ? _fail(VoiceProblem.nothing) : _finish(() => _onHeard?.call(said));
      }
      ..onListenError = (id, reason) {
        if (id != _id || !state.listening) return;
        _fail(VoiceProblem.values.asNameMap()[reason] ?? VoiceProblem.failed);
      }
      ..onSpoken = (id) {
        if (id != _id || state.speaking == null) return;
        final done = _onSpoken;
        state = const VoiceState();
        done?.call();
      };
    return const VoiceState();
  }

  void _finish(void Function() then) {
    state = const VoiceState();
    then();
  }

  void _fail(VoiceProblem problem) => _finish(() => _onProblem?.call(problem));

  /// Listens until a pause; then exactly one of the two callbacks runs, unless [cancel] came first.
  Future<void> listen({
    required void Function(String text) onHeard,
    required void Function(VoiceProblem problem) onProblem,
  }) async {
    final id = ++_id;
    _onHeard = onHeard;
    _onProblem = onProblem;
    state = const VoiceState(listening: true);
    try {
      await _platform.stopSpeaking();
      if (!await _platform.available()) {
        if (id == _id) _fail(VoiceProblem.unavailable);
        return;
      }
      if (!await _platform.requestMicrophone()) {
        if (id == _id) _fail(VoiceProblem.denied);
        return;
      }
      if (id == _id) await _platform.listen(id, S.language.speechTag);
    } catch (_) {
      if (id == _id && state.listening) _fail(VoiceProblem.failed);
    }
  }

  /// Ends listening and uses what was heard.
  Future<void> stopListening() => _quietly(_platform.stopListening);

  /// Reads [text] aloud. [key] tells the screen which text it is.
  Future<void> speak(String text, {Object key = 'text', void Function()? onDone}) async {
    final id = ++_id;
    _onSpoken = onDone;
    state = VoiceState(speaking: key);
    try {
      await _platform.cancelListening();
      if (id == _id) await _platform.speak(id, speechParts(speakable(text)), S.language.speechTag);
    } catch (_) {
      if (id != _id) return;
      state = const VoiceState();
      onDone?.call();
    }
  }

  /// Stops listening and speaking; no callback runs.
  Future<void> cancel() async {
    _id++;
    state = const VoiceState();
    await _quietly(_platform.cancelListening);
    await _quietly(_platform.stopSpeaking);
  }

  Future<void> _quietly(Future<void> Function() action) async {
    try {
      await action();
    } catch (_) {
      // Voice is a convenience: a phone without it must not break the screen.
    }
  }
}

/// [markdown] as it should be read aloud: no code blocks, links or symbols.
String speakable(String markdown) {
  var text = markdown.replaceAll(RegExp(r'```.*?(?:```|$)', dotAll: true), ' ');
  text = text.replaceAllMapped(RegExp(r'!?\[([^\]]*)\]\([^)]*\)'), (m) => m.group(1)!);
  text = text.replaceAll(RegExp(r'https?://\S+'), ' ');
  text = text.replaceAll(RegExp(r'^\s*\|?[\s:|-]{3,}\|?\s*$', multiLine: true), '');
  text = text.replaceAll(RegExp(r'^\s*(?:#{1,6}|[-*+]|>)\s+', multiLine: true), '');
  text = text.replaceAll(RegExp(r'[*`_#|]+'), ' ');
  text = text.replaceAll(RegExp(r'[ \t]+'), ' ').replaceAll(RegExp(r' ?\n\s*'), '\n').trim();
  return text;
}

/// Cut at sentence ends into pieces the phone's reader accepts.
List<String> speechParts(String text, {int max = 3000}) {
  final parts = <String>[];
  var rest = text.trim();
  while (rest.length > max) {
    final window = rest.substring(0, max);
    var cut = window.lastIndexOf(RegExp(r'[.!?\n]\s?'));
    if (cut < max ~/ 2) cut = window.lastIndexOf(' ');
    cut = cut <= 0 ? max : cut + 1;
    parts.add(rest.substring(0, cut).trim());
    rest = rest.substring(cut).trim();
  }
  if (rest.isNotEmpty) parts.add(rest);
  return parts;
}
