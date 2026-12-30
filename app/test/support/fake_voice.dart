/// Scriptable [VoicePlatform]: the test decides what is heard and when speaking ends.
library;

import 'package:kumanda/state/voice.dart';

class FakeVoice implements VoicePlatform {
  bool hasRecognizer = true;
  bool allowMicrophone = true;
  final List<List<String>> spoken = [];
  int listens = 0;
  int cancels = 0;
  int speechStops = 0;
  int id = 0;

  @override
  void Function(int id, String text)? onPartial;
  @override
  void Function(int id, String text)? onHeard;
  @override
  void Function(int id, String reason)? onListenError;
  @override
  void Function(int id)? onSpoken;

  void partial(String text) => onPartial?.call(id, text);
  void hear(String text) => onHeard?.call(id, text);
  void fail(String reason) => onListenError?.call(id, reason);
  void finishSpeaking() => onSpoken?.call(id);

  @override
  Future<bool> available() async => hasRecognizer;
  @override
  Future<bool> requestMicrophone() async => allowMicrophone;
  @override
  Future<void> listen(int id, String language) async {
    this.id = id;
    listens++;
  }

  @override
  Future<void> stopListening() async {}
  @override
  Future<void> cancelListening() async => cancels++;
  @override
  Future<void> speak(int id, List<String> parts, String language) async {
    this.id = id;
    spoken.add(parts);
  }

  @override
  Future<void> stopSpeaking() async => speechStops++;
}
