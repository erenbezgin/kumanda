/// "Şimdi": what waits for the user, what runs, what got done today.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../notifications/approval_safety.dart';
import '../protocol/bridge_client.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/pc_conversations.dart';
import '../state/providers.dart';
import 'connection_diagnosis_screen.dart';
import 'conversation_screen.dart';
import 'format.dart';
import 'plain_request.dart';
import 'sessions_screen.dart';
import 'start_task.dart';
import 'theme.dart';
import 'widgets/agent_style.dart';
import 'widgets/connection_banner.dart';
import 'widgets/section_header.dart';

class NowScreen extends ConsumerStatefulWidget {
  const NowScreen({super.key});

  @override
  ConsumerState<NowScreen> createState() => _NowScreenState();
}

class _NowScreenState extends ConsumerState<NowScreen> {
  late final Timer _clock;

  @override
  void initState() {
    super.initState();
    _clock = Timer.periodic(const Duration(seconds: 15), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _clock.cancel();
    super.dispose();
  }

  Future<void> _refresh() async {
    try {
      await ref.read(bridgeStoreProvider.notifier).refreshSessions();
      await ref.read(pcConversationsProvider.notifier).refresh();
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(bridgeStoreProvider);
    final onPc = ref.watch(pcConversationsProvider).items;
    final status = StatusColors.of(context);
    final now = DateTime.now();
    final approvals = state.approvals.values.toList();
    final working = <SessionInfo>[], finished = <SessionInfo>[], open = <SessionInfo>[];
    for (final session in state.sessionList) {
      if (session.state == SessionState.running || session.state == SessionState.starting) {
        if (state.approvalsFor(session.sessionId).isEmpty) working.add(session);
      } else if (_isToday(session.lastTurn?.endedAt, now)) {
        finished.add(session);
      } else if (session.isOpen) {
        open.add(session);
      }
    }
    final epoch = DateTime.fromMillisecondsSinceEpoch(0);
    finished.sort((a, b) => (b.lastTurn?.endedAt ?? epoch).compareTo(a.lastTurn?.endedAt ?? epoch));
    final empty = approvals.isEmpty && working.isEmpty && finished.isEmpty && open.isEmpty;

    return Scaffold(
      appBar: AppBar(
        title: Text(S.navNow),
        actions: [
          const _PcChip(),
          IconButton(
            tooltip: S.history,
            icon: const Icon(Icons.history),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => const SessionsScreen()),
            ),
          ),
        ],
      ),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: RefreshIndicator(
              onRefresh: _refresh,
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.only(bottom: 96),
                children: [
                  if (approvals.isNotEmpty) SectionHeader(S.waitingForYou, color: status.waiting.text),
                  for (final approval in approvals)
                    _WaitingCard(key: ValueKey(approval.request.permissionId), approval: approval),
                  if (working.isNotEmpty) SectionHeader(S.workingNow, color: status.working.text),
                  for (final session in working) _WorkingCard(key: ValueKey(session.sessionId), session: session, now: now),
                  if (finished.isNotEmpty) SectionHeader(S.doneToday, color: status.done.text),
                  for (final session in finished) TaskTile(key: ValueKey(session.sessionId), session: session),
                  if (open.isNotEmpty) SectionHeader(S.readyToContinue),
                  for (final session in open) TaskTile(key: ValueKey(session.sessionId), session: session),
                  if (empty)
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: Column(
                        children: [
                          Icon(Icons.auto_awesome_outlined, size: 48, color: Theme.of(context).colorScheme.outline),
                          const SizedBox(height: 16),
                          Text(S.nothingYetTitle, style: Theme.of(context).textTheme.titleMedium),
                          const SizedBox(height: 8),
                          Text(S.nothingYetBody, textAlign: TextAlign.center),
                        ],
                      ),
                    ),
                  if (onPc.isNotEmpty)
                    SectionHeader(
                      S.onThePc,
                      action: TextButton(
                        onPressed: () => Navigator.of(context).push(
                          MaterialPageRoute<void>(builder: (_) => const ConversationsScreen()),
                        ),
                        child: Text(S.allOfThem),
                      ),
                    ),
                  for (final conversation in onPc.take(3)) ConversationTile(conversation),
                ],
              ),
            ),
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () => startFromSheet(context, ref),
        icon: const Icon(Icons.add),
        label: Text(S.newTask),
      ),
    );
  }

  static bool _isToday(DateTime? time, DateTime now) {
    final local = time?.toLocal();
    return local != null && local.year == now.year && local.month == now.month && local.day == now.day;
  }
}

/// Whether the PC can be reached; tapping explains why not.
class _PcChip extends ConsumerWidget {
  const _PcChip();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final phase = ref.watch(bridgeStatusProvider.select((s) => s.phase));
    final colors = StatusColors.of(context);
    final (String text, StatusColor color) = switch (phase) {
      BridgePhase.connected => (S.pcOnline, colors.done),
      BridgePhase.waiting || BridgePhase.authFailed => (S.pcOffline, colors.failed),
      _ => (S.pcConnecting, colors.working),
    };
    return ActionChip(
      visualDensity: VisualDensity.compact,
      backgroundColor: color.surface,
      side: BorderSide.none,
      avatar: Icon(Icons.circle, size: 10, color: color.text),
      label: Text(text, style: TextStyle(color: color.text)),
      onPressed: () => Navigator.of(context).push(
        MaterialPageRoute<void>(builder: (_) => const ConnectionDiagnosisScreen()),
      ),
    );
  }
}

class _StatusCard extends StatelessWidget {
  const _StatusCard({required this.color, required this.onTap, required this.children});

  final StatusColor color;
  final VoidCallback onTap;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Card(
    margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
    elevation: 0,
    color: color.surface,
    clipBehavior: Clip.antiAlias,
    child: InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 12, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: children),
      ),
    ),
  );
}

/// Longer than this cannot be read whole on the card, so it is not approved from it.
const _readableAtOnce = 180;

class _WaitingCard extends ConsumerWidget {
  const _WaitingCard({super.key, required this.approval});

  final PendingApproval approval;

  void _answer(BuildContext context, WidgetRef ref, PermissionDecision decision) {
    if (!ref.read(bridgeStoreProvider.notifier).answer(approval, decision)) {
      showError(context, S.answerNeedsConnection);
      return;
    }
    unawaited(ref.read(notificationControllerProvider).cancelApproval(approval.request.permissionId));
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final color = StatusColors.of(context).waiting;
    final request = approval.request;
    final session = ref.watch(bridgeStoreProvider.select((s) => s.sessions[request.sessionId]));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final plain = plainRequest(request.toolCall);
    final detail = toolCommand(request.toolCall) ??
        (request.toolCall.locations.isEmpty ? toolInputPreview(request.toolCall) : request.toolCall.locations.join('\n'));
    final cwd = session?.cwd ?? '';
    final quick = detail.length <= _readableAtOnce && isQuickApproveAllowed(request, cwd: cwd);
    final canAnswer = connected && approval.sent == null;
    void open() => openSession(context, request.sessionId);
    return _StatusCard(
      color: color,
      onTap: open,
      children: [
        Text(plain.title, style: theme.textTheme.titleMedium?.copyWith(color: color.text)),
        Text(
          [?session?.title, folderName(cwd.isEmpty ? request.sessionId : cwd)].join(' · '),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: theme.textTheme.bodySmall,
        ),
        if (detail.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              detail,
              maxLines: 6,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
            ),
          ),
        const SizedBox(height: 8),
        Text(quick ? plain.help : S.lookFirst, style: theme.textTheme.bodySmall),
        Align(
          alignment: AlignmentDirectional.centerEnd,
          child: Wrap(
            spacing: 8,
            children: [
              TextButton(
                onPressed: canAnswer ? () => _answer(context, ref, PermissionDecision.deny) : null,
                child: const Text(S.deny),
              ),
              if (quick)
                FilledButton(
                  onPressed: canAnswer ? () => _answer(context, ref, PermissionDecision.allow) : null,
                  child: const Text(S.approve),
                )
              else
                FilledButton.tonal(onPressed: open, child: Text(S.seeDetails)),
            ],
          ),
        ),
      ],
    );
  }
}

class _WorkingCard extends ConsumerWidget {
  const _WorkingCard({super.key, required this.session, required this.now});

  final SessionInfo session;
  final DateTime now;

  Future<void> _stop(BuildContext context, WidgetRef ref) async {
    try {
      await ref.read(bridgeStoreProvider.notifier).cancel(session.sessionId);
    } catch (e) {
      if (context.mounted) showError(context, errorText(e));
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final color = StatusColors.of(context).working;
    final timeline = ref.watch(bridgeStoreProvider.select((s) => s.timeline(session.sessionId)));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final since = timeline.lastAskedAt;
    final doing = timeline.lastTool?.call.title;
    return _StatusCard(
      color: color,
      onTap: () => openSession(context, session.sessionId),
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    session.title ?? S.untitledTask,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.titleMedium?.copyWith(color: color.text),
                  ),
                  Text(
                    [
                      folderName(session.cwd),
                      if (since != null) formatDuration(now.toUtc().difference(since.toUtc()).inMilliseconds.clamp(0, 1 << 40)),
                    ].join(' · '),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ),
            IconButton(
              tooltip: S.stop,
              onPressed: connected ? () => _stop(context, ref) : null,
              icon: Icon(Icons.stop_circle_outlined, color: connected ? color.text : null),
            ),
          ],
        ),
        const SizedBox(height: 4),
        Text(
          doing ?? S.justStarted,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 8),
        LinearProgressIndicator(minHeight: 2, color: color.text),
        const SizedBox(height: 4),
      ],
    );
  }
}

/// A session as a task: what was asked, and how it went.
class TaskTile extends ConsumerWidget {
  const TaskTile({super.key, required this.session, this.showFolder = true});

  final SessionInfo session;
  final bool showFolder;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = StatusColors.of(context);
    final turn = session.lastTurn;
    final agent = ref.watch(bridgeStoreProvider.select((s) => s.agent(session.agent)?.title)) ?? S.agentName(session.agent);
    final waiting = ref.watch(bridgeStoreProvider.select((s) => s.approvalsFor(session.sessionId).isNotEmpty));
    final running = session.state == SessionState.running;
    final testsFailed = turn?.verification == VerificationState.failed;
    final outcome = waiting
        ? S.waitingForYou
        : running
        ? S.workingNow
        : switch (turn?.status) {
            TurnStatus.completed => S.turnSummary(
              files: turn!.changedFiles,
              passed: turn.verification == VerificationState.passed,
              failed: testsFailed,
            ),
            TurnStatus.cancelledByUser => S.turnCancelled,
            TurnStatus.error => S.turnFailed,
            _ => '',
          };
    final (IconData, Color)? mark = waiting
        ? (Icons.hourglass_top, colors.waiting.text)
        : running
        ? (Icons.sync, colors.working.text)
        : switch (turn?.status) {
            TurnStatus.completed when !testsFailed => (Icons.check_circle, colors.done.text),
            TurnStatus.completed || TurnStatus.error => (Icons.error_outline, colors.failed.text),
            _ => null,
          };
    return ListTile(
      leading: AgentAvatar(session.agent, enabled: session.isOpen),
      title: Text(session.title ?? S.untitledTask, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text(
        [
          if (outcome.isNotEmpty) outcome,
          if (showFolder) folderName(session.cwd) else agent,
          relativeTime(turn?.endedAt ?? session.createdAt, DateTime.now()),
        ].join(' · '),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      trailing: mark == null ? null : Icon(mark.$1, color: mark.$2),
      onTap: () => openSession(context, session.sessionId),
    );
  }
}
