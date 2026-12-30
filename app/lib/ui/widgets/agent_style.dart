/// How each agent looks in the app: an icon and a color, used wherever a
/// session or an approval needs to say which agent it belongs to.
library;

import 'package:flutter/material.dart';

class AgentStyle {
  const AgentStyle(this.icon, this.color);

  final IconData icon;
  final Color color;
}

AgentStyle agentStyle(String agent) => switch (agent) {
  'claude' => const AgentStyle(Icons.auto_awesome, Color(0xFFE08A6B)),
  'codex' => const AgentStyle(Icons.terminal, Color(0xFF2BB58C)),
  'gemini' => const AgentStyle(Icons.diamond_outlined, Color(0xFF6E9BF7)),
  _ => const AgentStyle(Icons.smart_toy_outlined, Color(0xFF9E9E9E)),
};

class AgentAvatar extends StatelessWidget {
  const AgentAvatar(this.agent, {super.key, this.size = 40, this.enabled = true});

  final String agent;
  final double size;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final style = agentStyle(agent);
    final theme = Theme.of(context);
    final light = theme.brightness == Brightness.light;
    final color = !enabled
        ? theme.disabledColor
        : light
        ? Color.lerp(style.color, Colors.black, 0.3)! // the plain colors are too pale on white
        : style.color;
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.18),
        shape: BoxShape.circle,
        border: Border.all(color: color.withValues(alpha: 0.6)),
      ),
      child: Icon(style.icon, color: color, size: size * 0.55),
    );
  }
}
