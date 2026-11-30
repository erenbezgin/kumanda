import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/models.dart';
import 'package:kumanda/state/session_choices.dart';

const neon = ModelChoice(id: 'gemini-4-neon', name: 'Gemini 4 Neon', efforts: ['low', 'high', 'xhigh'], defaultEffort: 'high');
const flash = ModelChoice(id: 'gemini-3.8-flash', name: 'Gemini 3.8 Flash', efforts: ['low', 'high'], defaultEffort: 'high');

AgentInfo gemini({bool agyAvailable = true}) => AgentInfo(
  id: 'gemini',
  title: 'Gemini',
  availability: AgentAvailability.available,
  defaultBackend: agyAvailable ? 'antigravity' : 'gemini-cli',
  backends: [
    const AgentBackend(
      id: 'gemini-cli',
      title: 'Gemini CLI',
      availability: AgentAvailability.available,
      models: [ModelChoice(id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro')],
    ),
    AgentBackend(
      id: 'antigravity',
      title: 'Antigravity (agy)',
      availability: agyAvailable ? AgentAvailability.available : AgentAvailability.notLoggedIn,
      models: const [neon, flash],
    ),
  ],
);

void main() {
  test('nothing remembered: the default backend and defaults', () {
    expect(resolveChoice(gemini(), null), const SessionChoice(backend: 'antigravity'));
  });

  test('a remembered choice is kept while it is still offered', () {
    const remembered = SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'xhigh');
    expect(resolveChoice(gemini(), remembered), remembered);
  });

  test('an effort the model does not take falls back to its default', () {
    const remembered = SessionChoice(backend: 'antigravity', model: 'gemini-3.8-flash', effort: 'xhigh');
    expect(resolveChoice(gemini(), remembered),
        const SessionChoice(backend: 'antigravity', model: 'gemini-3.8-flash', effort: 'high'));
  });

  test('a model that is gone or a backend that cannot run falls back', () {
    expect(resolveChoice(gemini(), const SessionChoice(backend: 'antigravity', model: 'old-model', effort: 'low')),
        const SessionChoice(backend: 'antigravity', effort: 'low'));
    expect(resolveChoice(gemini(agyAvailable: false), const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon')),
        const SessionChoice(backend: 'gemini-cli'));
  });

  test('older bridges without backends get no options', () {
    const claude = AgentInfo(id: 'claude', title: 'Claude Code', availability: AgentAvailability.available);
    expect(resolveChoice(claude, const SessionChoice(backend: 'x', model: 'y')), const SessionChoice());
  });

  test('choices are remembered per agent and survive a restart', () async {
    final storage = MemoryChoicesStorage();
    var container = ProviderContainer(overrides: [choicesStorageProvider.overrideWithValue(storage)]);
    await container.read(sessionChoicesProvider.future);
    await container.read(sessionChoicesProvider.notifier).rememberSession(
      'gemini', const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'low'), startIde: 'vscode');
    await container.read(sessionChoicesProvider.notifier).rememberSession('claude', const SessionChoice(), startIde: null);
    container.dispose();

    container = ProviderContainer(overrides: [choicesStorageProvider.overrideWithValue(storage)]);
    final choices = await container.read(sessionChoicesProvider.future);
    expect(choices.lastAgent, 'claude');
    expect(choices.byAgent['gemini'], const SessionChoice(backend: 'antigravity', model: 'gemini-4-neon', effort: 'low'));
    expect(choices.startIde, isNull);
    expect(choices.lastIde, 'vscode');
    container.dispose();
  });

  test('unreadable storage starts fresh', () async {
    final container = ProviderContainer(
      overrides: [choicesStorageProvider.overrideWithValue(MemoryChoicesStorage('{not json'))],
    );
    expect((await container.read(sessionChoicesProvider.future)).byAgent, isEmpty);
    container.dispose();
    expect(jsonDecode(jsonEncode(const SessionChoice(model: 'm').toJson())), {'model': 'm'});
  });
}
