/// The user's projects, and inside one: its tasks, files and changes.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../state/app_settings.dart';
import '../state/bridge_store.dart';
import '../state/projects.dart';
import '../state/providers.dart';
import '../state/session_choices.dart';
import 'files/files_screen.dart';
import 'format.dart';
import 'git/changes_view.dart';
import 'now_screen.dart';
import 'start_task.dart';
import 'terminal/terminal_folder_picker.dart';
import 'terminal/terminal_screen.dart';
import 'widgets/composer.dart';
import 'widgets/connection_banner.dart';

class ProjectsScreen extends ConsumerWidget {
  const ProjectsScreen({super.key});

  void _open(BuildContext context, String path) => unawaited(
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => ProjectScreen(path: path))),
  );

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final roots = ref.watch(allowedRootsProvider);
    final sessions = ref.watch(bridgeStoreProvider.select((s) => s.sessionList));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final projects = projectsOf(roots.value ?? const [], sessions);
    final now = DateTime.now();
    return Scaffold(
      appBar: AppBar(title: Text(S.navProjects)),
      body: Column(
        children: [
          const ConnectionBanner(),
          Expanded(
            child: RefreshIndicator(
              onRefresh: () => ref.refresh(allowedRootsProvider.future).then((_) {}, onError: (Object _) {}),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                children: [
                  if (projects.isEmpty)
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: roots.isLoading
                          ? const Center(child: CircularProgressIndicator())
                          : Text(
                              roots.hasError ? errorText(roots.error!) : S.projectsEmpty,
                              textAlign: TextAlign.center,
                            ),
                    ),
                  for (final project in projects)
                    ListTile(
                      leading: const Icon(Icons.folder_special_outlined),
                      title: Text(project.name),
                      subtitle: Text(
                        [
                          if (project.open > 0) S.openTasks(project.open),
                          if (project.lastUsed != null) relativeTime(project.lastUsed, now),
                          project.path,
                        ].join(' · '),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                      ),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => _open(context, project.path),
                    ),
                  const Divider(),
                  ListTile(
                    leading: const Icon(Icons.create_new_folder_outlined),
                    title: Text(S.otherFolder),
                    enabled: connected,
                    onTap: () async {
                      final path = await showFolderPicker(context);
                      if (path != null && context.mounted) _open(context, path);
                    },
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class ProjectScreen extends StatelessWidget {
  const ProjectScreen({super.key, required this.path});

  final String path;

  @override
  Widget build(BuildContext context) => DefaultTabController(
    length: 3,
    child: Scaffold(
      appBar: AppBar(
        title: Text(folderName(path), overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(
            tooltip: S.openTerminalHere,
            icon: const Icon(Icons.terminal),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(builder: (_) => TerminalScreen(folder: path)),
            ),
          ),
        ],
        bottom: TabBar(
          tabs: [Tab(text: S.tabAgents), Tab(text: S.tabFiles), Tab(text: S.tabChanged)],
        ),
      ),
      body: TabBarView(
        children: [
          _TasksTab(path: path),
          FilesScreen(initialPath: path, embedded: true),
          Column(
            children: [
              const ConnectionBanner(),
              Expanded(child: ChangesView(path: path)),
            ],
          ),
        ],
      ),
    ),
  );
}

class _TasksTab extends ConsumerStatefulWidget {
  const _TasksTab({required this.path});

  final String path;

  @override
  ConsumerState<_TasksTab> createState() => _TasksTabState();
}

class _TasksTabState extends ConsumerState<_TasksTab> with AutomaticKeepAliveClientMixin {
  final _prompt = TextEditingController();
  String? _agent;
  bool _separate = false;
  bool _starting = false;

  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    _prompt.dispose();
    super.dispose();
  }

  Future<void> _start() async {
    final text = _prompt.text.trim();
    final state = ref.read(bridgeStoreProvider);
    final remembered = ref.read(sessionChoicesProvider).value;
    final agent = (_agent == null ? null : state.agent(_agent!)) ?? defaultAgent(state, remembered);
    if (text.isEmpty) return;
    if (agent == null) {
      showError(context, S.noAgentAvailable);
      return;
    }
    setState(() => _starting = true);
    final choice = resolveChoice(agent, remembered?.byAgent[agent.id]);
    final store = ref.read(bridgeStoreProvider.notifier);
    try {
      final cwd = _separate ? await store.gitWorktreeAdd(widget.path, name: text.split('\n').first) : widget.path;
      final sessionId = await store.newSession(
            cwd: cwd,
            agent: agent.id,
            backend: choice.backend,
            model: choice.model,
            effort: choice.effort,
          );
      unawaited(
        ref.read(sessionChoicesProvider.notifier).rememberSession(agent.id, choice, startIde: remembered?.startIde),
      );
      if (!mounted) return;
      _prompt.clear();
      openSession(context, sessionId, firstPrompt: text);
    } catch (e) {
      if (mounted) showError(context, errorText(e));
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  void _fill(String text) => _prompt.value = TextEditingValue(
    text: text,
    selection: TextSelection.collapsed(offset: text.length),
  );

  Future<void> _addJob() async {
    final job = await showDialog<ReadyJob>(context: context, builder: (_) => const _AddJobDialog());
    if (job != null) await ref.read(appSettingsProvider.notifier).addJob(job);
  }

  Future<void> _removeJob(ReadyJob job) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(S.jobDeleteQuestion),
        content: Text(job.name),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context, false), child: const Text(S.cancel)),
          FilledButton(onPressed: () => Navigator.pop(context, true), child: const Text(S.delete)),
        ],
      ),
    );
    if (confirmed ?? false) await ref.read(appSettingsProvider.notifier).removeJob(job);
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final state = ref.watch(bridgeStoreProvider);
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final remembered = ref.watch(sessionChoicesProvider).value;
    final own = ref.watch(appSettingsProvider.select((s) => s.value?.jobs)) ?? const [];
    final agent = (_agent == null ? null : state.agent(_agent!)) ?? defaultAgent(state, remembered);
    final key = folderKey(widget.path);
    final sessions = [for (final s in state.sessionList) if (folderKey(s.cwd) == key) s];
    return Column(
      children: [
        const ConnectionBanner(),
        Expanded(
          child: sessions.isEmpty
              ? Center(
                  child: Padding(
                    padding: const EdgeInsets.all(32),
                    child: Text(S.noTasksInProject, textAlign: TextAlign.center),
                  ),
                )
              : ListView(
                  children: [
                    for (final session in sessions)
                      TaskTile(key: ValueKey(session.sessionId), session: session, showFolder: false),
                  ],
                ),
        ),
        Composer(
          controller: _prompt,
          hint: S.newTaskHint,
          busy: _starting,
          canSend: connected,
          onSend: _start,
          above: SizedBox(
            height: 52,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
              children: [
                if (agent != null)
                  PopupMenuButton<String>(
                    tooltip: S.agentLabel,
                    onSelected: (id) async {
                      if (id.isNotEmpty) {
                        setState(() => _agent = id);
                        return;
                      }
                      final text = _prompt.text.trim();
                      final started = await startFromSheet(
                        context,
                        ref,
                        folder: widget.path,
                        firstPrompt: text.isEmpty ? null : text,
                      );
                      if (started && mounted) _prompt.clear();
                    },
                    itemBuilder: (_) => [
                      for (final option in state.agents)
                        if (option.isAvailable) PopupMenuItem(value: option.id, child: Text(option.title)),
                      const PopupMenuDivider(),
                      PopupMenuItem(value: '', child: Text(S.moreOptions)),
                    ],
                    child: Chip(
                      avatar: const Icon(Icons.smart_toy_outlined, size: 18),
                      label: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [Text(agent.title), const Icon(Icons.arrow_drop_down, size: 18)],
                      ),
                    ),
                  ),
                if (state.features.files.write && !isSeparateCopy(widget.path))
                  Padding(
                    padding: const EdgeInsets.only(left: 8),
                    child: FilterChip(
                      tooltip: S.separateCopyHelp,
                      label: Text(S.separateCopy),
                      selected: _separate,
                      onSelected: (value) {
                        setState(() => _separate = value);
                        if (value) {
                          ScaffoldMessenger.of(context)
                            ..hideCurrentSnackBar()
                            ..showSnackBar(SnackBar(content: Text(S.separateCopyHelp)));
                        }
                      },
                    ),
                  ),
                for (final job in ReadyJob.builtIn)
                  Padding(
                    padding: const EdgeInsets.only(left: 8),
                    child: ActionChip(label: Text(job.name), onPressed: () => _fill(job.text)),
                  ),
                for (final job in own)
                  Padding(
                    padding: const EdgeInsets.only(left: 8),
                    child: InputChip(
                      label: Text(job.name),
                      onPressed: () => _fill(job.text),
                      onDeleted: () => _removeJob(job),
                    ),
                  ),
                Padding(
                  padding: const EdgeInsets.only(left: 8),
                  child: ActionChip(
                    avatar: const Icon(Icons.add, size: 18),
                    label: Text(S.addJob),
                    onPressed: _addJob,
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

class _AddJobDialog extends StatefulWidget {
  const _AddJobDialog();

  @override
  State<_AddJobDialog> createState() => _AddJobDialogState();
}

class _AddJobDialogState extends State<_AddJobDialog> {
  final _name = TextEditingController();
  final _text = TextEditingController();

  @override
  void dispose() {
    _name.dispose();
    _text.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text(S.jobAddTitle),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          TextField(controller: _name, maxLength: 30, decoration: InputDecoration(labelText: S.jobNameLabel)),
          const SizedBox(height: 8),
          TextField(
            controller: _text,
            minLines: 2,
            maxLines: 6,
            decoration: InputDecoration(labelText: S.jobTextLabel),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: const Text(S.cancel)),
      ListenableBuilder(
        listenable: Listenable.merge([_name, _text]),
        builder: (context, _) {
          final name = _name.text.trim(), text = _text.text.trim();
          return FilledButton(
            onPressed: name.isEmpty || text.isEmpty
                ? null
                : () => Navigator.pop(context, ReadyJob(name: name, text: text)),
            child: Text(S.addJob),
          );
        },
      ),
    ],
  );
}
