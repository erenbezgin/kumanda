/// Choosing the agent for a new session. Agents the bridge cannot run are
/// shown greyed out with the bridge's reason and cannot be picked.
library;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/models.dart';
import 'agent_style.dart';

class AgentPicker extends StatelessWidget {
  const AgentPicker({super.key, required this.agents, required this.selected, required this.onSelected});

  final List<AgentInfo> agents;
  final String? selected;
  final ValueChanged<String>? onSelected;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (agents.isEmpty) return Text(S.noAgents, style: theme.textTheme.bodyMedium);
    return Column(
      children: [
        for (final agent in agents)
          _AgentTile(
            key: ValueKey('agent-${agent.id}'),
            agent: agent,
            selected: agent.id == selected,
            onTap: agent.isAvailable && onSelected != null ? () => onSelected!(agent.id) : null,
          ),
      ],
    );
  }
}

class _AgentTile extends StatelessWidget {
  const _AgentTile({super.key, required this.agent, required this.selected, required this.onTap});

  final AgentInfo agent;
  final bool selected;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final available = agent.isAvailable;
    final style = agentStyle(agent.id);
    return Card(
      margin: const EdgeInsets.symmetric(vertical: 3),
      color: selected ? style.color.withValues(alpha: 0.14) : colors.surfaceContainerLow,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: BorderSide(color: selected ? style.color : Colors.transparent, width: 1.5),
      ),
      child: ListTile(
        enabled: available,
        onTap: onTap,
        leading: AgentAvatar(agent.id, size: 36, enabled: available),
        title: Text(agent.title),
        subtitle: available
            ? null
            : Text('${S.agentAvailability(agent.availability)} · ${agent.message}',
                maxLines: 3, overflow: TextOverflow.ellipsis),
        trailing: selected ? Icon(Icons.check_circle, color: style.color) : null,
      ),
    );
  }
}
