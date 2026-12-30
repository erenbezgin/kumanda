/// Bottom sheet for starting a session: pick the agent, its options (CLI,
/// model, effort, IDE) and a folder inside the bridge's allowed_roots
/// (browsed with `folders/list`). Pops with the new session id.
///
/// The options picked last for each agent are remembered on the phone.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/models.dart';
import '../state/bridge_store.dart';
import '../state/session_choices.dart';
import 'format.dart';
import 'widgets/agent_picker.dart';
import 'widgets/session_options.dart';
import 'widgets/shared_folder_warning.dart';

class NewSessionSheet extends ConsumerStatefulWidget {
  const NewSessionSheet({super.key, this.initialPath});

  /// The folder already chosen, or null to start at the allowed ones.
  final String? initialPath;

  @override
  ConsumerState<NewSessionSheet> createState() => _NewSessionSheetState();
}

class _NewSessionSheetState extends ConsumerState<NewSessionSheet> {
  String? _agent;
  FolderListing? _listing;
  bool _loading = false;
  bool _starting = false;
  String? _error;

  /// Choices made in this sheet, by agent; the remembered ones fill the rest.
  final Map<String, SessionChoice> _choices = {};
  SessionChoices _remembered = const SessionChoices();
  String? _startIde;

  @override
  void initState() {
    super.initState();
    _agent = _firstAvailable(ref.read(bridgeStoreProvider).agents);
    _open(widget.initialPath);
    ref.read(sessionChoicesProvider.future).then((remembered) {
      if (!mounted) return;
      setState(() {
        _remembered = remembered;
        _startIde = remembered.startIde;
        final last = remembered.lastAgent;
        final agents = ref.read(bridgeStoreProvider).agents;
        if (last != null && agents.any((a) => a.id == last && a.isAvailable)) _agent = last;
      });
    }, onError: (Object _) {});
    // Statuses may have changed since connecting (a CLI signed in, models listed).
    ref.read(bridgeStoreProvider.notifier).refreshAgents().catchError((Object _) {});
  }

  SessionChoice _choiceFor(AgentInfo agent) =>
      resolveChoice(agent, _choices[agent.id] ?? _remembered.byAgent[agent.id]);

  Future<void> _editOptions(AgentInfo agent) async {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (context) => _OptionsSheet(
        agentId: agent.id,
        choice: _choiceFor(agent),
        startIde: _startIde,
        onChanged: (choice) => setState(() => _choices[agent.id] = choice),
        onStartIdeChanged: (ide) => setState(() => _startIde = ide),
      ),
    );
  }

  Future<void> _open(String? path) async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final listing = await ref.read(bridgeStoreProvider.notifier).listFolders(path);
      if (mounted) setState(() => _listing = listing);
    } catch (e) {
      if (mounted) setState(() => _error = '${S.foldersFailed} ${errorText(e)}');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  static String? _firstAvailable(List<AgentInfo> agents) {
    for (final agent in agents) {
      if (agent.isAvailable) return agent.id;
    }
    return null;
  }

  Future<void> _start(String cwd, AgentInfo agent) async {
    setState(() {
      _starting = true;
      _error = null;
    });
    final choice = _choiceFor(agent);
    final store = ref.read(bridgeStoreProvider.notifier);
    final messenger = ScaffoldMessenger.of(context);
    final ide = ref.read(bridgeStoreProvider).ide(_startIde);
    try {
      final sessionId = await store.newSession(
        cwd: cwd,
        agent: agent.id,
        backend: choice.backend,
        model: choice.model,
        effort: choice.effort,
      );
      unawaited(ref.read(sessionChoicesProvider.notifier).rememberSession(agent.id, choice, startIde: ide?.id));
      if (ide != null) {
        store.openInIde(cwd, ide.id).catchError((Object e) {
          messenger.showSnackBar(SnackBar(content: Text(S.ideOpenFailedAfterStart(errorText(e)))));
        });
      }
      if (mounted) Navigator.of(context).pop(sessionId);
    } catch (e) {
      if (mounted) setState(() => _error = errorText(e));
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = ref.watch(bridgeStoreProvider);
    final agents = state.agents;
    final agent = _agent ?? _firstAvailable(agents);
    final agentInfo = agent == null ? null : state.agent(agent);
    final listing = _listing;
    final path = listing?.path;
    final others = path == null ? const <SessionInfo>[] : state.openSessionsIn(path);
    return SizedBox(
      height: MediaQuery.sizeOf(context).height * 0.85,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(S.newSessionTitle, style: theme.textTheme.titleLarge),
            const SizedBox(height: 16),
            Text(S.agentLabel, style: theme.textTheme.labelLarge),
            const SizedBox(height: 8),
            AgentPicker(
              agents: agents,
              selected: agent,
              onSelected: _starting ? null : (id) => setState(() => _agent = id),
            ),
            if (agentInfo != null && (agentInfo.backends.isNotEmpty || state.ides.isNotEmpty)) ...[
              const SizedBox(height: 8),
              SessionOptionsTile(
                agent: agentInfo,
                choice: _choiceFor(agentInfo),
                startIde: state.ide(_startIde),
                onTap: _starting ? null : () => _editOptions(agentInfo),
              ),
            ],
            const SizedBox(height: 16),
            Text(S.folderLabel, style: theme.textTheme.labelLarge),
            const SizedBox(height: 4),
            Text(path ?? S.allowedFolders, style: theme.textTheme.bodyMedium),
            if (listing != null && !listing.isRootList)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _loading || _starting ? null : () => _open(listing.parent),
                  icon: const Icon(Icons.arrow_upward),
                  label: Text(listing.parent != null ? S.upOneFolder : S.backToRoots),
                ),
              ),
            const Divider(),
            Expanded(child: _folderList(theme, listing)),
            if (listing?.truncated ?? false) Text(S.foldersTruncated, style: theme.textTheme.bodySmall),
            if (others.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: SharedFolderWarning(agents: [for (final s in others) state.agent(s.agent)?.title ?? S.agentName(s.agent)]),
              ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(_error!, style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.error)),
              ),
            const SizedBox(height: 8),
            FilledButton.icon(
              onPressed: path != null && agentInfo != null && !_starting && !_loading
                  ? () => _start(path, agentInfo)
                  : null,
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
              icon: _starting
                  ? const SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.play_arrow),
              label: Text(
                _starting
                    ? S.startingSession
                    : agent == null
                    ? S.noAgentAvailable
                    : path == null
                    ? S.pickFolderFirst
                    : S.startHere,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _folderList(ThemeData theme, FolderListing? listing) {
    if (_loading && listing == null) return const Center(child: CircularProgressIndicator());
    if (listing == null) {
      return Center(child: TextButton(onPressed: () => _open(null), child: const Text(S.retry)));
    }
    if (listing.folders.isEmpty) {
      return Center(
        child: Text(
          listing.isRootList ? S.noAllowedRoots : S.noSubfolders,
          textAlign: TextAlign.center,
          style: theme.textTheme.bodyMedium,
        ),
      );
    }
    return Stack(
      children: [
        ListView.builder(
          itemCount: listing.folders.length,
          itemBuilder: (context, index) {
            final folder = listing.folders[index];
            return ListTile(
              leading: Icon(listing.isRootList ? Icons.folder_special_outlined : Icons.folder_outlined),
              title: Text(folder.name),
              subtitle: listing.isRootList ? Text(folder.path) : null,
              trailing: const Icon(Icons.chevron_right),
              enabled: !_starting,
              onTap: _loading ? null : () => _open(folder.path),
            );
          },
        ),
        if (_loading) const LinearProgressIndicator(),
      ],
    );
  }
}

/// The options form in its own sheet. It follows the store, so refreshed
/// model lists show up while it is open.
class _OptionsSheet extends ConsumerStatefulWidget {
  const _OptionsSheet({
    required this.agentId,
    required this.choice,
    required this.startIde,
    required this.onChanged,
    required this.onStartIdeChanged,
  });

  final String agentId;
  final SessionChoice choice;
  final String? startIde;
  final ValueChanged<SessionChoice> onChanged;
  final ValueChanged<String?> onStartIdeChanged;

  @override
  ConsumerState<_OptionsSheet> createState() => _OptionsSheetState();
}

class _OptionsSheetState extends ConsumerState<_OptionsSheet> {
  late SessionChoice _choice = widget.choice;
  late String? _startIde = widget.startIde;
  bool _refreshing = false;

  Future<void> _refresh() async {
    setState(() => _refreshing = true);
    try {
      await ref.read(bridgeStoreProvider.notifier).refreshAgents(refresh: true);
    } catch (e) {
      if (mounted) showError(context, '${S.modelsRefreshFailed} ${errorText(e)}');
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(bridgeStoreProvider);
    final agent = state.agent(widget.agentId);
    if (agent == null) return const SizedBox.shrink();
    final choice = resolveChoice(agent, _choice);
    return SafeArea(
      child: SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(16, 0, 16, 16 + MediaQuery.viewInsetsOf(context).bottom),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text('${S.optionsTitle} · ${agent.title}', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 16),
            SessionOptionsForm(
              agent: agent,
              choice: choice,
              ides: state.ides,
              startIde: _startIde,
              refreshing: _refreshing,
              onRefreshModels: agent.backends.isEmpty ? null : _refresh,
              onChanged: (next) {
                setState(() => _choice = next);
                widget.onChanged(next);
              },
              onStartIdeChanged: (ide) {
                setState(() => _startIde = ide);
                widget.onStartIdeChanged(ide);
              },
            ),
            const SizedBox(height: 16),
            FilledButton(onPressed: () => Navigator.of(context).pop(), child: const Text(S.done)),
          ],
        ),
      ),
    );
  }
}
