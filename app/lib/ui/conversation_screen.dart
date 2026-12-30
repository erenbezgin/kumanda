/// Follows a Claude conversation that runs on the PC, live and read-only.
/// Writing here continues a copy of it as a kumanda session.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/conversation_models.dart';
import '../state/bridge_store.dart';
import '../state/pc_conversations.dart';
import '../state/providers.dart';
import 'format.dart';
import 'session_screen.dart';
import 'theme.dart';
import 'widgets/chat_bubble.dart';
import 'widgets/composer.dart';
import 'widgets/connection_banner.dart';

const followInterval = Duration(milliseconds: 2500);

class ConversationsScreen extends ConsumerWidget {
  const ConversationsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final list = ref.watch(pcConversationsProvider);
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: Text(S.onThePc)),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: RefreshIndicator(
              onRefresh: () => ref.read(pcConversationsProvider.notifier).refresh(),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                children: [
                  if (!list.loaded && list.error == null)
                    const Padding(padding: EdgeInsets.all(48), child: Center(child: CircularProgressIndicator())),
                  if (list.unsupported || (list.items.isEmpty && (list.loaded || list.error != null)))
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: Text(
                        list.unsupported
                            ? S.conversationsOld
                            : list.error != null
                            ? errorText(list.error!)
                            : S.conversationsEmpty,
                        textAlign: TextAlign.center,
                        style: theme.textTheme.bodyLarge,
                      ),
                    ),
                  for (final item in list.items) ConversationTile(item),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class ConversationTile extends StatelessWidget {
  const ConversationTile(this.conversation, {super.key});

  final PcConversation conversation;

  @override
  Widget build(BuildContext context) {
    final working = StatusColors.of(context).working;
    final active = conversation.active;
    return ListTile(
      leading: Icon(active ? Icons.sensors : Icons.computer, color: active ? working.text : null),
      title: Text(conversation.title, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text(
        [
          folderName(conversation.cwd),
          active ? S.liveNow : relativeTime(conversation.updatedAt, DateTime.now()),
        ].join(' · '),
      ),
      trailing: const Icon(Icons.chevron_right),
      onTap: () => Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => ConversationScreen(conversationId: conversation.id, title: conversation.title),
        ),
      ),
    );
  }
}

class ConversationScreen extends ConsumerStatefulWidget {
  const ConversationScreen({super.key, required this.conversationId, this.title = ''});

  final String conversationId;
  final String title;

  @override
  ConsumerState<ConversationScreen> createState() => _ConversationScreenState();
}

class _ConversationScreenState extends ConsumerState<ConversationScreen> with WidgetsBindingObserver {
  final _prompt = TextEditingController();
  final _scroll = ScrollController();
  final List<ConversationItem> _items = [];
  PcConversation? _info;
  Timer? _timer;
  int _start = 0;
  int? _end;
  bool _hasMore = false;
  bool _loading = false;
  bool _loadingOlder = false;
  bool _starting = false;
  bool _visible = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _timer = Timer.periodic(followInterval, (_) => unawaited(_load()));
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _visible = state == AppLifecycleState.resumed || state == AppLifecycleState.inactive;
    if (_visible) unawaited(_load());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _prompt.dispose();
    _scroll.dispose();
    super.dispose();
  }

  /// The newest page first, then only what was written since.
  Future<void> _load() async {
    if (_loading || !mounted || !_visible || !ref.read(bridgeStatusProvider).isConnected) return;
    _loading = true;
    final first = _end == null;
    try {
      final page = await ref.read(bridgeStoreProvider.notifier).readConversation(widget.conversationId, after: _end);
      if (!mounted) return;
      final known = {for (final item in _items) item.id};
      final fresh = [for (final item in page.items) if (!known.contains(item.id)) item];
      final changed = fresh.isNotEmpty || _info?.active != page.info.active || _error != null || first;
      _end = page.end;
      if (!changed) return;
      setState(() {
        _info = page.info;
        _items.addAll(fresh);
        _error = null;
        if (first) {
          _start = page.start;
          _hasMore = page.hasMore;
        }
      });
    } catch (e) {
      if (mounted && (first || e is! TimeoutException)) setState(() => _error = errorText(e));
    } finally {
      _loading = false;
    }
  }

  Future<void> _loadOlder() async {
    if (_loadingOlder) return;
    setState(() => _loadingOlder = true);
    try {
      final page = await ref.read(bridgeStoreProvider.notifier).readConversation(widget.conversationId, before: _start);
      if (!mounted) return;
      final known = {for (final item in _items) item.id};
      setState(() {
        _items.insertAll(0, [for (final item in page.items) if (!known.contains(item.id)) item]);
        _start = page.start;
        _hasMore = page.hasMore;
      });
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    } finally {
      if (mounted) setState(() => _loadingOlder = false);
    }
  }

  Future<void> _continue() async {
    final text = _prompt.text.trim();
    final info = _info;
    if (text.isEmpty || info == null) return;
    if (!ref.read(bridgeStatusProvider).isConnected) {
      showError(context, S.errorNotConnected);
      return;
    }
    if (info.active) {
      final go = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text(S.continueActiveTitle),
          content: Text(S.continueActiveBody),
          actions: [
            TextButton(onPressed: () => Navigator.pop(context, true), child: Text(S.continueAnyway)),
            FilledButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          ],
        ),
      );
      if (go != true || !mounted) return;
    }
    setState(() => _starting = true);
    final store = ref.read(bridgeStoreProvider.notifier);
    try {
      final sessionId = await store.newSession(cwd: info.cwd, agent: 'claude', resume: info.id);
      if (!mounted) return;
      _prompt.clear();
      unawaited(
        Navigator.of(context).pushReplacement(
          MaterialPageRoute<void>(builder: (_) => SessionScreen(sessionId: sessionId, firstPrompt: text)),
        ),
      );
    } catch (e) {
      if (mounted) {
        setState(() => _starting = false);
        showError(context, errorText(e));
      }
    }
  }

  /// Consecutive tool steps become one row.
  List<List<ConversationItem>> get _rows {
    final rows = <List<ConversationItem>>[];
    for (final item in _items) {
      if (item.role == ConversationRole.tool && rows.isNotEmpty && rows.last.last.role == ConversationRole.tool) {
        rows.last.add(item);
      } else {
        rows.add([item]);
      }
    }
    return rows;
  }

  @override
  Widget build(BuildContext context) {
    ref.listen(bridgeStatusProvider.select((s) => s.isConnected), (_, connected) {
      if (connected) unawaited(_load());
    });
    final theme = Theme.of(context);
    final info = _info;
    final active = info?.active ?? false;
    final rows = _rows;
    final working = StatusColors.of(context).working;
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(info?.title ?? widget.title, maxLines: 1, overflow: TextOverflow.ellipsis),
            if (info != null)
              Text(
                [folderName(info.cwd), active ? S.liveNow : relativeTime(info.updatedAt, DateTime.now())].join(' · '),
                style: theme.textTheme.bodySmall?.copyWith(color: active ? working.text : null),
              ),
          ],
        ),
      ),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: info == null
                ? Center(
                    child: Padding(
                      padding: const EdgeInsets.all(32),
                      child: _error == null
                          ? const CircularProgressIndicator()
                          : Text(_error!, textAlign: TextAlign.center),
                    ),
                  )
                : ListView.builder(
                    controller: _scroll,
                    reverse: true, // newest at the bottom, and it stays there as lines arrive
                    padding: const EdgeInsets.symmetric(vertical: 8),
                    itemCount: rows.length + 1,
                    itemBuilder: (context, index) {
                      if (index == rows.length) return _top(theme);
                      final row = rows[rows.length - 1 - index];
                      final key = ValueKey(row.first.id);
                      return row.first.role == ConversationRole.tool
                          ? _Steps(row, key: key)
                          : ConversationBubble(row.first, key: key);
                    },
                  ),
          ),
          Composer(
            controller: _prompt,
            hint: S.continueHere,
            busy: _starting,
            canSend: connected && info != null,
            onSend: _continue,
          ),
        ],
      ),
    );
  }

  Widget _top(ThemeData theme) => Padding(
    padding: const EdgeInsets.all(12),
    child: _hasMore
        ? Center(
            child: _loadingOlder
                ? const CircularProgressIndicator()
                : TextButton.icon(
                    onPressed: _loadOlder,
                    icon: const Icon(Icons.history),
                    label: const Text(S.loadOlder),
                  ),
          )
        : Text(
            S.conversationReadOnly,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall?.copyWith(color: theme.colorScheme.outline),
          ),
  );
}

class ConversationBubble extends StatelessWidget {
  const ConversationBubble(this.item, {super.key});

  final ConversationItem item;

  @override
  Widget build(BuildContext context) => ChatBubble(
    id: item.id,
    text: item.text,
    mine: item.role == ConversationRole.user,
    voice: item.voice,
  );
}

class _Steps extends StatelessWidget {
  const _Steps(this.steps, {super.key});

  final List<ConversationItem> steps;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    String line(ConversationItem step) => step.text.isEmpty ? step.tool ?? '' : step.text;
    return ExpansionTile(
      dense: true,
      shape: const Border(),
      collapsedShape: const Border(),
      leading: const Icon(Icons.checklist, size: 20),
      title: Text(
        steps.length == 1 ? line(steps.first) : '${S.steps(steps.length, read: 0, changed: 0, ran: 0, failed: 0)}: ${line(steps.last)}',
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: theme.textTheme.bodySmall,
      ),
      childrenPadding: const EdgeInsets.fromLTRB(56, 0, 16, 8),
      expandedCrossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final step in steps)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Text([?step.tool, if (step.text.isNotEmpty) step.text].join(' · '), style: theme.textTheme.bodySmall),
          ),
      ],
    );
  }
}
