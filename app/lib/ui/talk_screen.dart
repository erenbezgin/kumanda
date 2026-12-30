/// Talking with an agent hands-free: speak, it works, it reads its answer
/// aloud and listens again. Approvals are only ever given by touch.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/providers.dart';
import '../state/timeline.dart';
import '../state/voice.dart';
import 'format.dart';
import 'theme.dart';
import 'widgets/approval_card.dart';
import 'widgets/chat_bubble.dart';
import 'widgets/voice_button.dart';

enum _Phase { paused, listening, working, speaking }

class TalkScreen extends ConsumerStatefulWidget {
  const TalkScreen({super.key, required this.sessionId});

  final String sessionId;

  @override
  ConsumerState<TalkScreen> createState() => _TalkScreenState();
}

class _TalkScreenState extends ConsumerState<TalkScreen> {
  _Phase _phase = _Phase.paused;
  String? _problem;
  String? _announced;
  late final VoiceController _voice = ref.read(voiceProvider.notifier);

  String get _id => widget.sessionId;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final state = ref.read(bridgeStoreProvider);
      if (state.approvalsFor(_id).isNotEmpty) {
        setState(() => _phase = _Phase.working);
        _announceApproval();
      } else if (state.sessions[_id]?.state == SessionState.running) {
        setState(() => _phase = _Phase.working);
      } else {
        unawaited(_listen());
      }
    });
  }

  @override
  void dispose() {
    Future.microtask(_voice.cancel);
    super.dispose();
  }

  Future<void> _listen() async {
    setState(() {
      _phase = _Phase.listening;
      _problem = null;
    });
    await _voice.listen(
      onHeard: _send,
      onProblem: (problem) {
        if (!mounted) return;
        setState(() {
          _phase = _Phase.paused;
          _problem = problem == VoiceProblem.hidden ? null : voiceProblemText(problem);
        });
      },
    );
  }

  void _send(String text) {
    if (!mounted) return;
    setState(() => _phase = _Phase.working);
    ref
        .read(bridgeStoreProvider.notifier)
        .prompt(_id, text)
        .then<void>(
          (_) {},
          onError: (Object e) {
            // A lost connection is shown by the banner's own state; the turn goes on at the PC.
            if (!mounted || e is TimeoutException) return;
            setState(() {
              _phase = _Phase.paused;
              _problem = errorText(e);
            });
          },
        );
  }

  /// What the agent said since the user's last message, its final message only.
  String _answer(SessionTimeline timeline) {
    for (final item in timeline.items.reversed) {
      if (item is MessageItem && item.role == MessageRole.agent) return item.text;
      if (item is MessageItem && item.role == MessageRole.user) break;
    }
    return S.finished;
  }

  void _turnEnded() {
    final answer = _answer(ref.read(bridgeStoreProvider).timeline(_id));
    setState(() => _phase = _Phase.speaking);
    unawaited(
      _voice.speak(
        answer,
        key: 'talk',
        onDone: () {
          if (mounted && _phase == _Phase.speaking) unawaited(_listen());
        },
      ),
    );
  }

  void _announceApproval() {
    final waiting = ref.read(bridgeStoreProvider).approvalsFor(_id);
    if (waiting.isEmpty || waiting.first.request.permissionId == _announced) return;
    _announced = waiting.first.request.permissionId;
    unawaited(_voice.speak(S.talkNeedsApproval, key: 'approval'));
  }

  void _tapMicrophone() {
    switch (_phase) {
      case _Phase.listening:
        unawaited(_voice.stopListening());
      case _Phase.paused || _Phase.speaking:
        unawaited(_listen());
      case _Phase.working:
        break;
    }
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(bridgeStoreProvider.select((s) => s.sessions[_id]?.state), (previous, next) {
      if (_phase == _Phase.working && previous == SessionState.running && next == SessionState.idle) _turnEnded();
      if (next == SessionState.closed) Navigator.of(context).maybePop();
    });
    ref.listen(bridgeStoreProvider.select((s) => s.approvalsFor(_id).firstOrNull?.request.permissionId), (_, next) {
      if (next != null) _announceApproval();
    });

    final theme = Theme.of(context);
    final status = StatusColors.of(context);
    final state = ref.watch(bridgeStoreProvider);
    final voice = ref.watch(voiceProvider);
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final approval = state.approvalsFor(_id).firstOrNull;
    final info = state.sessions[_id];
    final said = [
      for (final item in state.timeline(_id).items)
        if (item is MessageItem && item.role != MessageRole.thought) item,
    ];
    final (IconData icon, String text, StatusColor color) = switch (_phase) {
      _Phase.listening => (Icons.graphic_eq, S.talkListening, status.working),
      _Phase.working => (Icons.hourglass_top, S.talkWorking, status.waiting),
      _Phase.speaking => (Icons.volume_up, S.talkSpeaking, status.done),
      _Phase.paused => (Icons.mic, S.talkPaused, status.working),
    };

    return Scaffold(
      appBar: AppBar(title: Text(info?.title ?? S.talk, overflow: TextOverflow.ellipsis)),
      body: SafeArea(
        child: LayoutBuilder(
          builder: (context, constraints) => Column(
            children: [
              Expanded(
                child: ListView.builder(
                  reverse: true,
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  itemCount: said.length,
                  itemBuilder: (context, index) {
                    final item = said[said.length - 1 - index];
                    return ChatBubble(
                      key: ValueKey(item.seq),
                      id: 'm${item.seq}',
                      text: item.text,
                      mine: item.role == MessageRole.user,
                    );
                  },
                ),
              ),
              if (approval != null) ...[
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Text(S.talkApprovalNote, textAlign: TextAlign.center, style: theme.textTheme.bodySmall),
                ),
                ConstrainedBox(
                  constraints: BoxConstraints(maxHeight: constraints.maxHeight * 0.55),
                  child: ApprovalCard(
                    key: ValueKey(approval.request.permissionId),
                    request: approval.request,
                    sent: approval.sent,
                    enabled: connected,
                    onAnswer: (decision, note) {
                      if (!ref.read(bridgeStoreProvider.notifier).answer(approval, decision, note: note)) {
                        showError(context, S.answerNeedsConnection);
                        return;
                      }
                      unawaited(_voice.cancel());
                      unawaited(
                        ref.read(notificationControllerProvider).cancelApproval(approval.request.permissionId),
                      );
                    },
                  ),
                ),
              ] else ...[
                if (voice.partial.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.all(12),
                    child: Text(voice.partial, textAlign: TextAlign.center, style: theme.textTheme.titleMedium),
                  ),
                const SizedBox(height: 12),
                IconButton(
                  key: const Key('talk-microphone'),
                  tooltip: _phase == _Phase.listening ? S.stopListening : S.speak,
                  onPressed: connected && _phase != _Phase.working ? _tapMicrophone : null,
                  iconSize: 44,
                  padding: const EdgeInsets.all(24),
                  style: IconButton.styleFrom(
                    backgroundColor: color.surface,
                    foregroundColor: color.text,
                    disabledBackgroundColor: color.surface,
                    disabledForegroundColor: color.text,
                  ),
                  icon: Icon(icon),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(24, 12, 24, 4),
                  child: Text(
                    connected ? _problem ?? text : S.errorNotConnected,
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodyLarge,
                  ),
                ),
              ],
              TextButton(onPressed: () => Navigator.of(context).pop(), child: Text(S.talkEnd)),
              const SizedBox(height: 8),
            ],
          ),
        ),
      ),
    );
  }
}
