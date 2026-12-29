/// Home screen once paired: pending approvals, active and finished sessions.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/providers.dart';
import 'files/files_screen.dart';
import 'format.dart';
import 'new_session_sheet.dart';
import 'session_screen.dart';
import 'settings_screen.dart';
import 'terminal/terminal_screen.dart';
import 'widgets/agent_style.dart';
import 'widgets/connection_banner.dart';

class SessionsScreen extends ConsumerWidget {
  const SessionsScreen({super.key});

  static void open(BuildContext context, String sessionId) => Navigator.of(context).push(
    MaterialPageRoute<void>(builder: (_) => SessionScreen(sessionId: sessionId)),
  );

  Future<void> _newSession(BuildContext context, WidgetRef ref) async {
    if (!ref.read(bridgeStatusProvider).isConnected) {
      showError(context, S.errorNotConnected);
      return;
    }
    final sessionId = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => const NewSessionSheet(),
    );
    if (sessionId != null && context.mounted) open(context, sessionId);
  }

  Future<void> _forgetPairing(BuildContext context, WidgetRef ref) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text(S.forgetPairing),
        content: const Text(S.forgetPairingQuestion),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text(S.forget)),
        ],
      ),
    );
    if (confirmed ?? false) await ref.read(pairingProvider.notifier).forget();
  }

  Future<void> _refresh(BuildContext context, WidgetRef ref) async {
    try {
      await ref.read(bridgeStoreProvider.notifier).refreshSessions();
    } catch (e) {
      if (context.mounted) showError(context, errorText(e));
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final state = ref.watch(bridgeStoreProvider);
    final pairing = ref.watch(pairingProvider).value;
    final status = ref.watch(bridgeStatusProvider);
    final sessions = state.sessionList;
    final active = [for (final s in sessions) if (s.isOpen) s];
    final finished = [for (final s in sessions) if (!s.isOpen) s];
    final now = DateTime.now().toUtc();

    return Scaffold(
      appBar: AppBar(
        title: const Text(S.sessionsTitle),
        actions: [
          IconButton(
            tooltip: S.filesTitle,
            icon: const Icon(Icons.folder_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => const FilesScreen()),
            ),
          ),
          IconButton(
            tooltip: S.terminalTitle,
            icon: const Icon(Icons.terminal),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => const TerminalScreen()),
            ),
          ),
          IconButton(
            tooltip: S.settingsTitle,
            icon: const Icon(Icons.settings_outlined),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => const SettingsScreen()),
            ),
          ),
          PopupMenuButton<String>(
            onSelected: (choice) => switch (choice) {
              'refresh' => _refresh(context, ref),
              _ => _forgetPairing(context, ref),
            },
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'refresh', child: Text(S.refresh)),
              PopupMenuItem(value: 'forget', child: Text(S.forgetPairing)),
            ],
          ),
        ],
      ),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: RefreshIndicator(
              onRefresh: () => _refresh(context, ref),
              child: ListView(
                padding: const EdgeInsets.only(bottom: 96),
                children: [
                  if (state.approvals.isNotEmpty) _ApprovalsCard(state: state),
                  if (sessions.isEmpty)
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: Text(S.noSessions, textAlign: TextAlign.center, style: theme.textTheme.bodyLarge),
                    ),
                  if (active.isNotEmpty) _Header(S.activeSessions),
                  for (final session in active) _SessionTile(session: session, state: state, now: now),
                  if (finished.isNotEmpty) _Header(S.finishedSessions),
                  for (final session in finished) _SessionTile(session: session, state: state, now: now),
                  if (pairing != null)
                    Padding(
                      padding: const EdgeInsets.all(16),
                      child: Text(
                        S.connectedTo(
                          (status.address ?? pairing.primary).label,
                          state.bridgeVersion,
                          tailscale: (status.address ?? pairing.primary).isTailscale,
                        ),
                        textAlign: TextAlign.center,
                        style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => _newSession(context, ref),
        icon: const Icon(Icons.add),
        label: const Text(S.newSession),
      ),
    );
  }
}

class _Header extends StatelessWidget {
  const _Header(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 4),
      child: Text(text, style: theme.textTheme.labelLarge?.copyWith(color: theme.colorScheme.primary)),
    );
  }
}

class _ApprovalsCard extends StatelessWidget {
  const _ApprovalsCard({required this.state});

  final BridgeState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final approvals = state.approvals.values.toList();
    return Card(
      margin: const EdgeInsets.fromLTRB(12, 12, 12, 0),
      color: theme.colorScheme.tertiaryContainer,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
            child: Text(S.pendingApprovals(approvals.length), style: theme.textTheme.titleSmall),
          ),
          for (final approval in approvals)
            ListTile(
              leading: AgentAvatar(state.sessions[approval.request.sessionId]?.agent ?? '', size: 32),
              title: Text('${approval.request.toolLabel} · ${approval.request.toolCall.title}', maxLines: 1, overflow: TextOverflow.ellipsis),
              subtitle: Text(folderName(state.sessions[approval.request.sessionId]?.cwd ?? approval.request.sessionId)),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => SessionsScreen.open(context, approval.request.sessionId),
            ),
        ],
      ),
    );
  }
}

class _SessionTile extends StatelessWidget {
  const _SessionTile({required this.session, required this.state, required this.now});

  final SessionInfo session;
  final BridgeState state;
  final DateTime now;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final waiting = state.approvalsFor(session.sessionId).length;
    final stateText = session.isOpen
        ? S.sessionState(session.state.name)
        : '${S.sessionState(session.state.name)} (${S.closeReason(session.closeReason)})';
    final agentTitle = state.agent(session.agent)?.title ?? S.agentName(session.agent);
    final Widget? trailing = waiting > 0
        ? Badge(label: Text('$waiting'), child: const Icon(Icons.pending_actions))
        : session.state == SessionState.running
        ? SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2, color: colors.primary))
        : null;
    return ListTile(
      leading: AgentAvatar(session.agent, enabled: session.isOpen),
      title: Text(folderName(session.cwd)),
      subtitle: Text(
        '${[agentTitle, if (sessionOptionsText(state, session).isNotEmpty) sessionOptionsText(state, session)].join(' · ')}'
        ' · $stateText · ${relativeTime(session.createdAt, now)}\n${session.cwd}',
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      isThreeLine: true,
      trailing: trailing,
      onTap: () => SessionsScreen.open(context, session.sessionId),
    );
  }
}
