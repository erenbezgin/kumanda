/// Starting a session: with the agent and options used last, or from the sheet.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/providers.dart';
import '../state/session_choices.dart';
import 'format.dart';
import 'new_session_sheet.dart';
import 'session_screen.dart';

void openSession(BuildContext context, String sessionId, {String? firstPrompt}) => unawaited(
  Navigator.of(context).push(
    MaterialPageRoute<void>(builder: (_) => SessionScreen(sessionId: sessionId, firstPrompt: firstPrompt)),
  ),
);

/// The agent a new task goes to: the one used last if it can run, else the first that can.
AgentInfo? defaultAgent(BridgeState state, SessionChoices? remembered) {
  final available = [for (final agent in state.agents) if (agent.isAvailable) agent];
  return available.where((a) => a.id == remembered?.lastAgent).firstOrNull ?? available.firstOrNull;
}

/// The sheet with every option; opens the session it starts. True when one was started.
Future<bool> startFromSheet(BuildContext context, WidgetRef ref, {String? folder, String? firstPrompt}) async {
  if (!ref.read(bridgeStatusProvider).isConnected) {
    showError(context, S.errorNotConnected);
    return false;
  }
  final sessionId = await showModalBottomSheet<String>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    showDragHandle: true,
    builder: (_) => NewSessionSheet(initialPath: folder),
  );
  if (sessionId == null || !context.mounted) return false;
  openSession(context, sessionId, firstPrompt: firstPrompt);
  return true;
}
