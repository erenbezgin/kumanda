/// New-session options: which CLI runs the agent, the model, the effort and
/// whether to open the folder in an IDE on the PC.
///
/// [SessionOptionsTile] shows the current choice in one line; tapping it opens
/// [SessionOptionsForm] in a bottom sheet.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import '../../state/session_choices.dart';

/// One-line summary of [choice] for [agent], e.g. "Antigravity (agy) · Gemini 4 Neon · Yüksek".
String choiceSummary(AgentInfo agent, SessionChoice choice, IdeInfo? startIde) {
  final backend = agent.backend(choice.backend);
  final model = backend?.model(choice.model);
  return [
    if (backend != null && agent.backends.length > 1) backend.title,
    model?.name ?? choice.model ?? S.defaultChoice,
    if (choice.effort != null) S.effortName(choice.effort!),
    if (startIde != null) startIde.title,
  ].join(' · ');
}

class SessionOptionsTile extends StatelessWidget {
  const SessionOptionsTile({
    super.key,
    required this.agent,
    required this.choice,
    required this.startIde,
    required this.onTap,
  });

  final AgentInfo agent;
  final SessionChoice choice;
  final IdeInfo? startIde;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: EdgeInsets.zero,
      child: ListTile(
        key: const ValueKey('session-options'),
        leading: const Icon(Icons.tune),
        title: const Text(S.optionsLabel),
        subtitle: Text(choiceSummary(agent, choice, startIde), maxLines: 2, overflow: TextOverflow.ellipsis),
        trailing: const Icon(Icons.chevron_right),
        onTap: onTap,
      ),
    );
  }
}

/// The controls. Every change is reported at once through the callbacks.
class SessionOptionsForm extends StatelessWidget {
  const SessionOptionsForm({
    super.key,
    required this.agent,
    required this.choice,
    required this.ides,
    required this.startIde,
    required this.onChanged,
    required this.onStartIdeChanged,
    this.onRefreshModels,
    this.refreshing = false,
  });

  final AgentInfo agent;
  final SessionChoice choice;
  final List<IdeInfo> ides;
  final String? startIde;
  final ValueChanged<SessionChoice> onChanged;
  final ValueChanged<String?> onStartIdeChanged;
  final VoidCallback? onRefreshModels;
  final bool refreshing;

  void _pickBackend(AgentBackend backend) {
    // Another CLI has other models: start from its defaults.
    onChanged(resolveChoice(agent, SessionChoice(backend: backend.id)));
  }

  void _pickModel(AgentBackend backend, String? model) {
    final efforts = backend.effortsFor(model);
    final keep = efforts.contains(choice.effort) ? choice.effort : null;
    final effort = keep ?? (model == null ? null : backend.model(model)?.defaultEffort);
    onChanged(SessionChoice(backend: backend.id, model: model, effort: efforts.contains(effort) ? effort : null));
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final backend = agent.backend(choice.backend);
    final efforts = backend?.effortsFor(choice.model) ?? const <String>[];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        if (agent.backends.length > 1) ...[
          Text(S.backendLabel, style: theme.textTheme.labelLarge),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              for (final b in agent.backends)
                ChoiceChip(
                  key: ValueKey('backend-${b.id}'),
                  label: Text(b.title),
                  selected: b.id == backend?.id,
                  onSelected: b.isAvailable ? (_) => _pickBackend(b) : null,
                ),
            ],
          ),
          for (final b in agent.backends)
            if (!b.isAvailable)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text('${b.title}: ${S.agentAvailability(b.availability)} · ${b.message}',
                    style: theme.textTheme.bodySmall),
              ),
          const SizedBox(height: 16),
        ],
        if (backend != null) ...[
          Row(
            children: [
              Expanded(child: Text(S.modelLabel, style: theme.textTheme.labelLarge)),
              if (onRefreshModels != null)
                refreshing
                    ? const Padding(
                        padding: EdgeInsets.all(12),
                        child: SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2)),
                      )
                    : IconButton(tooltip: S.refreshModels, onPressed: onRefreshModels, icon: const Icon(Icons.refresh)),
            ],
          ),
          DropdownButtonFormField<String?>(
            key: ValueKey('model-${backend.id}-${choice.model}'),
            initialValue: backend.model(choice.model) == null ? null : choice.model,
            isExpanded: true,
            items: [
              DropdownMenuItem<String?>(value: null, child: Text(_defaultModelLabel(backend))),
              for (final model in backend.models)
                DropdownMenuItem<String?>(value: model.id, child: Text(model.name, overflow: TextOverflow.ellipsis)),
            ],
            onChanged: (model) => _pickModel(backend, model),
          ),
          if (backend.model(choice.model)?.description.isNotEmpty ?? false)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(backend.model(choice.model)!.description, style: theme.textTheme.bodySmall),
            ),
          if (!backend.modelsFromCli)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(S.modelsFromKnownList, style: theme.textTheme.bodySmall),
            ),
          if (efforts.isNotEmpty) ...[
            const SizedBox(height: 16),
            Text(S.effortLabel, style: theme.textTheme.labelLarge),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              children: [
                ChoiceChip(
                  key: const ValueKey('effort-default'),
                  label: const Text(S.defaultChoice),
                  selected: choice.effort == null,
                  onSelected: (_) => onChanged(SessionChoice(backend: backend.id, model: choice.model)),
                ),
                for (final effort in efforts)
                  ChoiceChip(
                    key: ValueKey('effort-$effort'),
                    label: Text(S.effortName(effort)),
                    selected: choice.effort == effort,
                    onSelected: (_) =>
                        onChanged(SessionChoice(backend: backend.id, model: choice.model, effort: effort)),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 16),
        ],
        Text(S.startInIde, style: theme.textTheme.labelLarge),
        if (ides.isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(S.noIdesFound, style: theme.textTheme.bodySmall),
          )
        else
          DropdownButtonFormField<String?>(
            key: const ValueKey('start-ide'),
            initialValue: ides.any((i) => i.id == startIde) ? startIde : null,
            isExpanded: true,
            items: [
              const DropdownMenuItem<String?>(value: null, child: Text(S.noIdeChoice)),
              for (final ide in ides) DropdownMenuItem<String?>(value: ide.id, child: Text(ide.title)),
            ],
            onChanged: onStartIdeChanged,
          ),
      ],
    );
  }

  static String _defaultModelLabel(AgentBackend backend) {
    final name = backend.model(backend.defaultModel)?.name;
    return name == null ? S.defaultChoice : '${S.defaultChoice} ($name)';
  }
}
