import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/state/voice.dart';

import '../support/fake_voice.dart';

void main() {
  late FakeVoice phone;
  late ProviderContainer container;
  VoiceController voice() => container.read(voiceProvider.notifier);
  VoiceState state() => container.read(voiceProvider);

  setUp(() {
    phone = FakeVoice();
    container = ProviderContainer(overrides: [voicePlatformProvider.overrideWithValue(phone)]);
    addTearDown(container.dispose);
    container.listen(voiceProvider, (_, _) {});
  });

  test('what is heard arrives once, after the partial words', () async {
    final heard = <String>[];
    await voice().listen(onHeard: heard.add, onProblem: (p) => fail('$p'));
    phone.partial('testleri');
    expect((state().listening, state().partial), (true, 'testleri'));
    phone.hear(' testleri çalıştır ');
    phone.hear('ikinci');
    expect(heard, ['testleri çalıştır']);
    expect(state().listening, isFalse);
  });

  test('silence, no permission and no recognizer are told apart', () async {
    final problems = <VoiceProblem>[];
    Future<void> listen() => voice().listen(onHeard: (t) => fail(t), onProblem: problems.add);
    await listen();
    phone.hear('  ');
    phone.allowMicrophone = false;
    await listen();
    phone.hasRecognizer = false;
    await listen();
    expect(problems, [VoiceProblem.nothing, VoiceProblem.denied, VoiceProblem.unavailable]);
    expect(phone.listens, 1);
  });

  test('a late result of a cancelled listen is dropped', () async {
    await voice().listen(onHeard: (t) => fail(t), onProblem: (p) => fail('$p'));
    final old = phone.id;
    await voice().cancel();
    phone.onHeard!(old, 'geç kalan');
    phone.onListenError!(old, 'failed');
    expect(state().listening, isFalse);
  });

  test('listening stops the reading, so the phone does not hear itself', () async {
    var done = 0;
    await voice().speak('Merhaba', key: 'm1', onDone: () => done++);
    expect(state().speaking, 'm1');
    await voice().listen(onHeard: (_) {}, onProblem: (_) {});
    expect(phone.speechStops, 1);
    expect((state().speaking, done), (null, 0));
    await voice().speak('Bitti', onDone: () => done++);
    phone.finishSpeaking();
    expect((state().speaking, done), (null, 1));
  });

  test('markdown is read as plain sentences', () {
    expect(
      speakable('## Bitti\n\n- **3 dosya** değişti: [app.dart](lib/app.dart)\n```sh\nrm -rf x\n```\nBak: https://a.b/c `x`'),
      'Bitti\n3 dosya değişti: app.dart\nBak: x',
    );
  });

  test('long text is cut at sentences and nothing is lost', () {
    final text = List.generate(100, (i) => 'Cümle $i burada biter.').join(' ');
    final parts = speechParts(text, max: 200);
    expect(parts.every((p) => p.length <= 200 && p.endsWith('.')), isTrue);
    expect(parts.join(' '), text);
    expect(speechParts('a' * 450, max: 200).map((p) => p.length), [200, 200, 50]);
  });
}
