/// Compact extra-key strip shown above the soft keyboard in the terminal:
/// Esc, Tab, sticky Ctrl, Ctrl+C, arrow keys, paste, and quick commands.
library;

import 'package:flutter/material.dart';
import 'package:xterm/xterm.dart';

import '../../l10n/strings.dart';

class TerminalKeyBar extends StatelessWidget {
  const TerminalKeyBar({
    super.key,
    required this.ctrlSticky,
    required this.enabled,
    required this.onToggleCtrl,
    required this.onKey,
    required this.onCtrlC,
    required this.onPaste,
    required this.onQuickCommands,
  });

  final bool ctrlSticky;
  final bool enabled;
  final VoidCallback onToggleCtrl;
  final ValueChanged<TerminalKey> onKey;
  final VoidCallback onCtrlC;
  final VoidCallback onPaste;
  final VoidCallback onQuickCommands;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Material(
      color: colors.surfaceContainerHigh,
      child: SizedBox(
        height: 44,
        child: SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: 6),
          child: Row(
            children: [
              _KeyButton(
                label: S.terminalKeyEsc,
                onTap: enabled ? () => onKey(TerminalKey.escape) : null,
              ),
              _KeyButton(
                label: S.terminalKeyTab,
                onTap: enabled ? () => onKey(TerminalKey.tab) : null,
              ),
              _KeyButton(
                label: S.terminalKeyCtrl,
                active: ctrlSticky,
                onTap: enabled ? onToggleCtrl : null,
              ),
              _KeyButton(
                label: S.terminalKeyCtrlC,
                onTap: enabled ? onCtrlC : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalKeyUp,
                icon: Icons.keyboard_arrow_up,
                onTap: enabled ? () => onKey(TerminalKey.arrowUp) : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalKeyDown,
                icon: Icons.keyboard_arrow_down,
                onTap: enabled ? () => onKey(TerminalKey.arrowDown) : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalKeyLeft,
                icon: Icons.keyboard_arrow_left,
                onTap: enabled ? () => onKey(TerminalKey.arrowLeft) : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalKeyRight,
                icon: Icons.keyboard_arrow_right,
                onTap: enabled ? () => onKey(TerminalKey.arrowRight) : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalKeyPaste,
                icon: Icons.content_paste,
                onTap: enabled ? onPaste : null,
              ),
              _IconKeyButton(
                tooltip: S.terminalQuickCommands,
                icon: Icons.bolt_outlined,
                onTap: enabled ? onQuickCommands : null,
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _KeyButton extends StatelessWidget {
  const _KeyButton({
    required this.label,
    required this.onTap,
    this.active = false,
  });

  final String label;
  final VoidCallback? onTap;
  final bool active;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final bg = active ? colors.primary : colors.surfaceContainerHighest;
    final fg = active
        ? colors.onPrimary
        : (onTap == null ? colors.onSurface.withValues(alpha: 0.38) : colors.onSurface);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 3),
      child: Material(
        color: bg,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          borderRadius: BorderRadius.circular(8),
          onTap: onTap,
          child: Container(
            height: 32,
            padding: const EdgeInsets.symmetric(horizontal: 10),
            alignment: Alignment.center,
            child: Text(
              label,
              style: theme.textTheme.labelMedium?.copyWith(
                color: fg,
                fontFamily: 'monospace',
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _IconKeyButton extends StatelessWidget {
  const _IconKeyButton({
    required this.tooltip,
    required this.icon,
    required this.onTap,
  });

  final String tooltip;
  final IconData icon;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 2),
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: colors.surfaceContainerHighest,
          borderRadius: BorderRadius.circular(8),
          child: InkWell(
            borderRadius: BorderRadius.circular(8),
            onTap: onTap,
            child: SizedBox(
              width: 34,
              height: 32,
              child: Icon(
                icon,
                size: 18,
                color: onTap == null
                    ? colors.onSurface.withValues(alpha: 0.38)
                    : colors.onSurface,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
