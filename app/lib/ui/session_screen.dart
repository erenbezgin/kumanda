/// One session: the live timeline, its pending approvals and the prompt box,
/// and in a second tab the repository's changes (read-only git).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../notifications/notification_controller.dart';
import '../protocol/jsonrpc.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/providers.dart';
import '../state/session_choices.dart';
import '../state/timeline.dart';
import 'format.dart';
import 'git/changes_view.dart';
import 'talk_screen.dart';
import 'widgets/agent_style.dart';
import 'widgets/approval_card.dart';
import 'widgets/approval_mode.dart';
import 'widgets/composer.dart';
import 'widgets/connection_banner.dart';
import 'widgets/shared_folder_warning.dart';
import 'widgets/timeline_tiles.dart';

class SessionScreen extends ConsumerStatefulWidget {
  const SessionScreen({super.key, required this.sessionId, this.initialPermissionId, this.firstPrompt});

  final String sessionId;

  /// Sent once when the screen opens: what the user already typed to start this session.
  final String? firstPrompt;
  final String? initialPermissionId;

  @override
  ConsumerState<SessionScreen> createState() => _SessionScreenState();
}

class _SessionScreenState extends ConsumerState<SessionScreen> {
  final _prompt = TextEditingController();
  late final NotificationController _notifications;
  bool _sending = false;
  String? _historyError;

  String get _id => widget.sessionId;

  @override
  void initState() {
    super.initState();
    _notifications = ref.read(notificationControllerProvider);
    _notifications.setActiveSession(_id);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _ensureHistory();
      final first = widget.firstPrompt;
      if (first != null && mounted) {
        _prompt.text = first;
        _send();
      }
    });
  }

  @override
  void dispose() {
    _notifications.setActiveSession(null);
    _prompt.dispose();
    super.dispose();
  }

  void _ensureHistory({bool older = false}) {
    if (!mounted || !ref.read(bridgeStatusProvider).isConnected) return; // retried on reconnect
    final store = ref.read(bridgeStoreProvider.notifier);
    if (!older && ref.read(bridgeStoreProvider).timeline(_id).historyLoaded) return;
    if (store.isLoadingHistory(_id)) return;
    setState(() => _historyError = null);
    store
        .loadHistory(_id, older: older)
        .then<void>(
          (_) {
            if (mounted) setState(() {});
          },
          onError: (Object e) {
            if (mounted) setState(() => _historyError = errorText(e));
          },
        );
    setState(() {}); // show the loading state
  }

  void _send() {
    final text = _prompt.text.trim();
    if (text.isEmpty) return;
    if (!ref.read(bridgeStatusProvider).isConnected) {
      showError(context, S.errorNotConnected);
      return;
    }
    _prompt.clear();
    setState(() => _sending = true);
    // The response only comes when the turn ends; progress arrives as events.
    // Only refusals (busy, closed session) are worth telling the user about.
    ref
        .read(bridgeStoreProvider.notifier)
        .prompt(_id, text)
        .then<void>(
          (_) {},
          onError: (Object e) {
            if (!mounted) return;
            setState(() => _sending = false);
            if (e is RpcException) {
              showError(context, errorText(e));
              if (_prompt.text.isEmpty) _prompt.text = text;
            }
          },
        );
  }

  Future<void> _cancel() async {
    try {
      await ref.read(bridgeStoreProvider.notifier).cancel(_id);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _rerunVerification() async {
    if (!ref.read(bridgeStatusProvider).isConnected) {
      showError(context, S.errorNotConnected);
      return;
    }
    try {
      await ref.read(bridgeStoreProvider.notifier).runVerification(_id);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _close() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text(S.closeSession),
        content: const Text(S.closeSessionQuestion),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text(S.close)),
        ],
      ),
    );
    if (!(confirmed ?? false)) return;
    try {
      await ref.read(bridgeStoreProvider.notifier).closeSession(_id);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _setMode(String mode, String? duration) async {
    try {
      await ref.read(bridgeStoreProvider.notifier).setApprovalMode(_id, mode, duration: duration);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  Future<void> _changeMode(SessionInfo info) async {
    final agent = ref.read(bridgeStoreProvider).agent(info.agent);
    final choice = await showModalBottomSheet<ModeChoice>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => ApprovalModeSheet(
        agent: info.agent,
        allowed: agent?.approvalModes ?? const [ApprovalModeInfo.ask],
        current: info.approvalMode,
      ),
    );
    if (choice != null) await _setMode(choice.mode, choice.duration);
  }

  Future<void> _openInIde(String cwd, IdeInfo ide) async {
    showError(context, S.openingInIde(ide.title));
    unawaited(ref.read(sessionChoicesProvider.notifier).rememberIde(ide.id));
    try {
      await ref.read(bridgeStoreProvider.notifier).openInIde(cwd, ide.id);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    }
  }

  void _answer(PendingApproval approval, PermissionDecision decision, String? note) {
    if (!ref.read(bridgeStoreProvider.notifier).answer(approval, decision, note: note)) {
      showError(context, S.answerNeedsConnection);
      return;
    }
    unawaited(_notifications.cancelApproval(approval.request.permissionId));
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(bridgeStatusProvider, (previous, next) {
      if (next.isConnected && !(previous?.isConnected ?? false)) _ensureHistory();
    });
    ref.listen(bridgeStoreProvider.select((s) => s.sessions[_id]?.state), (previous, next) {
      if (_sending && next != SessionState.idle) setState(() => _sending = false);
    });

    final theme = Theme.of(context);
    final state = ref.watch(bridgeStoreProvider);
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final info = state.sessions[_id];
    final timeline = state.timeline(_id);
    final items = timeline.items;
    final rows = timelineRows(items);
    final approvals = state.approvalsFor(_id);
    final shownApproval = approvals.isEmpty
        ? null
        : widget.initialPermissionId == null
        ? approvals.first
        : approvals.firstWhere(
            (a) => a.request.permissionId == widget.initialPermissionId,
            orElse: () => approvals.first,
          );
    final loading = ref.read(bridgeStoreProvider.notifier).isLoadingHistory(_id);
    final sessionState = info?.state ?? SessionState.unknown;
    final running = sessionState == SessionState.running;
    final open = info?.isOpen ?? false;
    final canRerunVerification =
        open && sessionState == SessionState.idle && (info?.verification.defined ?? false);
    final agentTitle = info == null ? '' : state.agent(info.agent)?.title ?? S.agentName(info.agent);
    final options = info == null ? '' : sessionOptionsText(state, info);
    final lastIde = ref.watch(sessionChoicesProvider.select((c) => c.value?.lastIde));
    final ides = [...state.ides]..sort((a, b) => (b.id == lastIde ? 1 : 0) - (a.id == lastIde ? 1 : 0));
    final neighbours = info == null || !open ? const <SessionInfo>[] : state.openSessionsIn(info.cwd, except: _id);

    // One extra row above the oldest item for history status and "load older".
    final header = _HistoryHeader(
      loading: loading,
      error: _historyError,
      canLoadOlder: timeline.historyLoaded && timeline.hasOlder,
      empty: items.isEmpty && timeline.historyLoaded,
      onRetry: () => _ensureHistory(),
      onLoadOlder: () => _ensureHistory(older: true),
    );

    final sessionTab = LayoutBuilder(
      builder: (context, constraints) => Column(
        children: [
          if (neighbours.isNotEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 6, 8, 0),
              child: SharedFolderWarning(
                agents: [for (final s in neighbours) state.agent(s.agent)?.title ?? S.agentName(s.agent)],
              ),
            ),
          Expanded(
            child: ListView.builder(
              reverse: true, // newest at the bottom, and it stays there as events arrive
              padding: const EdgeInsets.symmetric(vertical: 8),
              itemCount: rows.length + 1,
              itemBuilder: (context, index) {
                if (index == rows.length) return header;
                final row = rows[rows.length - 1 - index];
                final key = ValueKey(row.seq);
                final noTest = info != null && !info.verification.defined;
                return switch (row) {
                  StepsRow(:final steps) => StepsTile(key: key, steps: steps),
                  ItemRow(item: TurnEndItem(:final end), :final changedFiles?) when end.status == TurnStatus.completed =>
                    DoneCard(
                      key: key,
                      end: end,
                      changedFiles: changedFiles,
                      showNoTest: noTest,
                      onChanges: () => DefaultTabController.of(context).animateTo(1),
                    ),
                  ItemRow(:final item) => TimelineTile(key: key, item: item, showNoTest: noTest),
                };
              },
            ),
          ),
          if (shownApproval != null) ...[
            if (approvals.length > 1)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(S.moreApprovals(approvals.length - 1), style: theme.textTheme.labelMedium),
              ),
            // One card at a time, oldest first (or the tapped notification's approval).
            // Its middle scrolls inside this bound; the answers stay visible above the prompt bar.
            ConstrainedBox(
              constraints: BoxConstraints(maxHeight: constraints.maxHeight * 0.55),
              child: ApprovalCard(
                key: ValueKey(shownApproval.request.permissionId),
                request: shownApproval.request,
                sent: shownApproval.sent,
                enabled: connected,
                onAnswer: (decision, note) => _answer(shownApproval, decision, note),
              ),
            ),
          ],
          if (open)
            Composer(
              controller: _prompt,
              hint: S.continueHint,
              canSend: connected && sessionState == SessionState.idle && !_sending,
              onSend: _send,
              above: running ? _WorkingBar(agent: agentTitle, onStop: connected ? _cancel : null) : null,
            )
          else
            SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Text(S.sessionIsClosed, textAlign: TextAlign.center, style: theme.textTheme.bodyMedium),
              ),
            ),
        ],
      ),
    );

    return DefaultTabController(
      length: 2,
      child: Scaffold(
        appBar: AppBar(
          titleSpacing: 0,
          title: Row(
            children: [
              if (info != null) ...[AgentAvatar(info.agent, size: 34, enabled: open), const SizedBox(width: 10)],
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      info == null ? _id : info.title ?? folderName(info.cwd),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    Text(
                      info == null
                          ? ''
                          : [
                              if (info.title != null) folderName(info.cwd),
                              agentTitle,
                              S.sessionState(sessionState.name),
                              if (options.isNotEmpty) options,
                            ].join(' · '),
                      style: theme.textTheme.bodySmall,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ],
                ),
              ),
            ],
          ),
          bottom: const TabBar(
            tabs: [
              Tab(text: S.tabSession),
              Tab(text: S.tabChanges),
            ],
          ),
          actions: [
            if (open)
              IconButton(
                tooltip: S.talk,
                icon: const Icon(Icons.record_voice_over_outlined),
                onPressed: connected
                    ? () => Navigator.of(context).push(
                        MaterialPageRoute<void>(fullscreenDialog: true, builder: (_) => TalkScreen(sessionId: _id)),
                      )
                    : null,
              ),
            if (info != null && ides.isNotEmpty)
              PopupMenuButton<IdeInfo>(
                tooltip: S.openOnPc,
                icon: const Icon(Icons.desktop_windows_outlined),
                enabled: connected,
                onSelected: (ide) => _openInIde(info.cwd, ide),
                itemBuilder: (_) => [
                  for (final ide in ides) PopupMenuItem(value: ide, child: Text('${S.openOnPc}: ${ide.title}')),
                ],
              ),
            if (running && connected)
              IconButton(tooltip: S.stop, icon: const Icon(Icons.stop_circle_outlined), onPressed: _cancel),
            if (open)
              PopupMenuButton<String>(
                onSelected: (choice) => switch (choice) {
                  'verify' => _rerunVerification(),
                  _ => _close(),
                },
                itemBuilder: (_) => [
                  if (canRerunVerification)
                    PopupMenuItem(
                      value: 'verify',
                      enabled: connected,
                      child: const Text(S.rerunVerification),
                    ),
                  const PopupMenuItem(value: 'close', child: Text(S.closeSession)),
                ],
              ),
          ],
        ),
        body: Column(
          children: [
            const ConnectionBanner(),
            if (info != null && open)
              ApprovalModeStrip(
                mode: info.approvalMode,
                onChange: connected ? () => _changeMode(info) : null,
                onBackToAsk: connected ? () => _setMode(ApprovalModeInfo.ask, null) : null,
              ),
            Expanded(
              child: TabBarView(
                children: [
                  // LayoutBuilder: the height left once the keyboard is up, not the screen height.
                  sessionTab,
                  if (info == null) const SizedBox.shrink() else ChangesView(path: info.cwd, sessionId: _id),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _HistoryHeader extends StatelessWidget {
  const _HistoryHeader({
    required this.loading,
    required this.error,
    required this.canLoadOlder,
    required this.empty,
    required this.onRetry,
    required this.onLoadOlder,
  });

  final bool loading;
  final String? error;
  final bool canLoadOlder;
  final bool empty;
  final VoidCallback onRetry;
  final VoidCallback onLoadOlder;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final Widget child;
    if (loading) {
      child = const Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          SizedBox.square(dimension: 16, child: CircularProgressIndicator(strokeWidth: 2)),
          SizedBox(width: 8),
          Text(S.loadingHistory),
        ],
      );
    } else if (error != null) {
      child = Column(
        children: [
          Text('${S.historyFailed} $error', textAlign: TextAlign.center),
          TextButton(onPressed: onRetry, child: const Text(S.retry)),
        ],
      );
    } else if (canLoadOlder) {
      child = TextButton.icon(onPressed: onLoadOlder, icon: const Icon(Icons.history), label: const Text(S.loadOlder));
    } else if (empty) {
      child = Text(S.emptyTimeline, textAlign: TextAlign.center, style: theme.textTheme.bodyMedium);
    } else {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: const EdgeInsets.all(12),
      child: Center(child: child),
    );
  }
}

class _WorkingBar extends StatelessWidget {
  const _WorkingBar({required this.agent, required this.onStop});

  final String agent;
  final VoidCallback? onStop;

  @override
  Widget build(BuildContext context) => Column(
    mainAxisSize: MainAxisSize.min,
    children: [
      const LinearProgressIndicator(minHeight: 2),
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 8, 0),
        child: Row(
          children: [
            Expanded(child: Text(S.agentWorking(agent), style: Theme.of(context).textTheme.bodySmall)),
            TextButton.icon(onPressed: onStop, icon: const Icon(Icons.stop), label: const Text(S.stop)),
          ],
        ),
      ),
    ],
  );
}
