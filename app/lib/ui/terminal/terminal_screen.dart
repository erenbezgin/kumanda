/// Phone terminal screen: handles Android version check, PC feature switch,
/// terminal key pairing, biometric unlock, tabs, xterm view, extra-key row,
/// multi-line paste confirmation, quick commands, and the §5.4 warning.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:xterm/xterm.dart' hide TerminalController, TerminalState;

import '../../l10n/strings.dart';
import '../../protocol/file_models.dart';
import '../../protocol/terminal_models.dart';
import '../../state/bridge_store.dart';
import '../../state/providers.dart';
import '../../state/terminal_controller.dart';
import '../../state/terminal_settings.dart';
import '../format.dart';
import '../widgets/connection_banner.dart';
import 'terminal_folder_picker.dart';
import 'terminal_input.dart';
import 'terminal_key_bar.dart';
import 'terminal_pairing_view.dart';
import 'terminal_quick_commands_sheet.dart';
import 'terminal_warning.dart';

class TerminalScreen extends ConsumerStatefulWidget {
  const TerminalScreen({super.key, this.readClipboard, this.folder});

  /// Opened from a project: a terminal starts here as soon as it is unlocked.
  final String? folder;

  /// Injectable clipboard reader for tests.
  final Future<String?> Function()? readClipboard;

  @override
  ConsumerState<TerminalScreen> createState() => _TerminalScreenState();
}

class _TerminalScreenState extends ConsumerState<TerminalScreen> {
  final _terminalFocusNode = FocusNode();
  final _inputKey = GlobalKey<TerminalInputState>();
  bool _openedFolder = false;

  void _openFolderOnce() {
    if (_openedFolder || widget.folder == null || !ref.read(terminalControllerProvider).unlocked) return;
    _openedFolder = true;
    unawaited(_openNewTab());
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        unawaited(ref.read(terminalControllerProvider.notifier).ensureKeyStatus());
        _openFolderOnce();
      }
    });
  }

  @override
  void dispose() {
    _terminalFocusNode.dispose();
    super.dispose();
  }

  Future<String?> _defaultReadClipboard() async {
    final data = await Clipboard.getData(Clipboard.kTextPlain);
    return data?.text;
  }

  Future<bool> _ensureWarningAccepted() async {
    final settings = ref.read(terminalSettingsProvider).value ?? const TerminalSettings();
    if (settings.warningAccepted) return true;
    final accepted = await showTerminalWarningDialog(context, requireAccept: true);
    if (!accepted || !mounted) return false;
    await ref.read(terminalSettingsProvider.notifier).acceptWarning();
    return true;
  }

  Future<void> _openNewTab() async {
    if (!ref.read(bridgeStatusProvider).isConnected) {
      showError(context, S.errorNotConnected);
      return;
    }
    final warningOk = await _ensureWarningAccepted();
    if (!warningOk || !mounted) return;
    final cwd = widget.folder ?? await showTerminalFolderPicker(context);
    if (cwd == null || !mounted) return;
    await ref.read(terminalControllerProvider.notifier).openTab(cwd);
  }

  Future<void> _confirmCloseTab(TerminalTabState tab) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text(S.terminalCloseTabTitle),
        content: Text('${folderName(tab.cwd)}\n\n${S.terminalCloseTabQuestion}'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text(S.cancel),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text(S.close),
          ),
        ],
      ),
    );
    if (confirmed == true && mounted) {
      await ref.read(terminalControllerProvider.notifier).closeTab(tab.terminalId);
    }
  }

  Future<void> _confirmDeleteKey() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text(S.terminalDeleteKey),
        content: const Text(S.terminalDeleteKeyQuestion),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text(S.cancel),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text(S.delete),
          ),
        ],
      ),
    );
    if (confirmed == true && mounted) {
      await ref.read(terminalControllerProvider.notifier).deleteKey();
    }
  }

  Future<void> _paste() async {
    final reader = widget.readClipboard ?? _defaultReadClipboard;
    final text = await reader();
    if (!mounted) return;
    if (text == null || text.isEmpty) {
      showError(context, S.terminalClipboardEmpty);
      return;
    }
    if (containsLineBreak(text)) {
      final lines = text.split(RegExp(r'\r\n|\r|\n')).length;
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text(S.terminalPasteMultilineTitle),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(S.terminalPasteMultilineBody(lines)),
              const SizedBox(height: 12),
              ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 160),
                child: SingleChildScrollView(
                  child: Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: Theme.of(context).colorScheme.surfaceContainerLowest,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Text(
                      text,
                      style: Theme.of(context).textTheme.bodySmall?.copyWith(
                        fontFamily: 'monospace',
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text(S.cancel),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text(S.terminalPasteConfirm),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    ref.read(terminalControllerProvider.notifier).paste(text);
  }

  Future<void> _openQuickCommands() async {
    final cmd = await showQuickCommandsSheet(context);
    if (cmd == null || !mounted) return;
    ref.read(terminalControllerProvider.notifier).sendQuickCommand(cmd);
  }

  String _lockMessage(TerminalLockReason? reason) => switch (reason) {
    TerminalLockReason.idle => S.terminalLockIdle,
    TerminalLockReason.background => S.terminalLockBackground,
    TerminalLockReason.screenOff => S.terminalLockScreenOff,
    TerminalLockReason.switchedOff => S.terminalLockSwitchedOff,
    TerminalLockReason.tokenRotated => S.terminalLockTokenRotated,
    TerminalLockReason.tooManyAttempts => S.terminalLockTooManyAttempts,
    TerminalLockReason.badProof => S.terminalLockBadProof,
    TerminalLockReason.insecureTransport => S.errorFeatureInsecure,
    TerminalLockReason.elevated => S.errorFeatureElevated,
    TerminalLockReason.notPaired || TerminalLockReason.keyInvalidated => S.terminalNotPairedBody,
    TerminalLockReason.unlockRequired || null => S.terminalLockUnlockRequired,
  };

  @override
  Widget build(BuildContext context) {
    ref.listen(terminalControllerProvider.select((s) => s.unlocked), (_, unlocked) {
      if (unlocked) _openFolderOnce();
    });
    final theme = Theme.of(context);
    final features = ref.watch(bridgeStoreProvider.select((s) => s.features.terminal));
    final connected = ref.watch(bridgeStatusProvider.select((s) => s.isConnected));
    final termState = ref.watch(terminalControllerProvider);
    final settings = ref.watch(terminalSettingsProvider).value ?? const TerminalSettings();
    final controller = ref.read(terminalControllerProvider.notifier);

    final activeTab = termState.activeTab;
    final canAddTab =
        termState.unlocked &&
        connected &&
        termState.tabs.where((t) => !t.exited).length < termState.maxTabs;

    return Scaffold(
      appBar: AppBar(
        title: const Text(S.terminalTitle),
        actions: [
          IconButton(
            key: const ValueKey('terminal-warning-button'),
            tooltip: S.terminalWarningTitle,
            icon: const Icon(Icons.info_outline),
            onPressed: () => showTerminalWarningDialog(context),
          ),
          if (termState.hasKey == true)
            PopupMenuButton<String>(
              onSelected: (choice) {
                if (choice == 'quick') {
                  unawaited(_openQuickCommands());
                } else if (choice == 'delete') {
                  unawaited(_confirmDeleteKey());
                }
              },
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'quick', child: Text(S.terminalQuickCommands)),
                PopupMenuItem(value: 'delete', child: Text(S.terminalDeleteKey)),
              ],
            ),
        ],
      ),
      body: SafeArea(
        top: false,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const ConnectionBanner(),
            Expanded(
              child: _buildBody(
                theme,
                features: features,
                connected: connected,
                termState: termState,
                settings: settings,
                activeTab: activeTab,
                canAddTab: canAddTab,
                controller: controller,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(
    ThemeData theme, {
    required TerminalFeatures features,
    required bool connected,
    required TerminalState termState,
    required TerminalSettings settings,
    required TerminalTabState? activeTab,
    required bool canAddTab,
    required TerminalController controller,
  }) {
    if (termState.loadingKeyStatus && termState.keySupported == null) {
      return const Center(child: CircularProgressIndicator());
    }
    if (termState.keySupported == false) {
      return _UnsupportedView(showWarningInline: !settings.warningAccepted);
    }
    if (!features.enabled) {
      return _FeatureOffView(showWarningInline: !settings.warningAccepted);
    }
    if (!features.paired ||
        termState.hasKey == false ||
        termState.lockReason == TerminalLockReason.keyInvalidated) {
      return TerminalPairingView(
        pcPaired: features.paired,
        invalidated: termState.lockReason == TerminalLockReason.keyInvalidated,
        showWarningInline: !settings.warningAccepted,
        errorText: termState.lastError,
      );
    }
    if (!termState.unlocked) {
      return _LockedView(
        message: _lockMessage(termState.lockReason),
        errorText: termState.lastError,
        unlocking: termState.unlocking,
        connected: connected,
        showWarningInline: !settings.warningAccepted,
        onUnlock: () => unawaited(controller.unlock()),
      );
    }
    if (activeTab == null) {
      return ListView(
        padding: const EdgeInsets.all(24),
        children: [
          if (!settings.warningAccepted) ...[
            const TerminalWarningCard(),
            const SizedBox(height: 20),
          ],
          Icon(Icons.terminal, size: 56, color: theme.colorScheme.primary),
          const SizedBox(height: 16),
          Text(
            S.terminalNoTabs,
            style: theme.textTheme.titleMedium,
            textAlign: TextAlign.center,
          ),
          if (termState.lastError != null) ...[
            const SizedBox(height: 12),
            Text(
              termState.lastError!,
              style: theme.textTheme.bodyMedium?.copyWith(color: theme.colorScheme.error),
              textAlign: TextAlign.center,
            ),
          ],
          const SizedBox(height: 20),
          FilledButton.icon(
            onPressed: connected ? _openNewTab : null,
            icon: const Icon(Icons.add),
            label: const Text(S.terminalNewTab),
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
          ),
          const SizedBox(height: 24),
          const TerminalBiometricNotice(),
        ],
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _TabBarStrip(
          tabs: termState.tabs,
          activeId: activeTab.terminalId,
          canAdd: canAddTab,
          onSelect: (id) {
            controller.selectTab(id);
            _inputKey.currentState?.reset();
          },
          onClose: _confirmCloseTab,
          onAdd: _openNewTab,
        ),
        if (activeTab.exited)
          Material(
            color: theme.colorScheme.surfaceContainerHighest,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      activeTab.exitCode == null
                          ? S.terminalTabExited
                          : S.terminalTabExitedCode(activeTab.exitCode!),
                      style: theme.textTheme.bodySmall,
                    ),
                  ),
                  TextButton(
                    onPressed: () => _confirmCloseTab(activeTab),
                    child: const Text(S.close),
                  ),
                ],
              ),
            ),
          ),
        if (termState.lastError != null)
          Material(
            color: theme.colorScheme.errorContainer,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
              child: Text(
                termState.lastError!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onErrorContainer,
                ),
              ),
            ),
          ),
        Expanded(
          child: TerminalInput(
            key: _inputKey,
            focusNode: _terminalFocusNode,
            onText: activeTab.terminal.textInput,
            onBackspace: () => activeTab.terminal.keyInput(TerminalKey.backspace),
            onEnter: () => activeTab.terminal.keyInput(TerminalKey.enter),
            child: TerminalView(
              activeTab.terminal,
              key: ValueKey(activeTab.terminalId),
              theme: TerminalThemes.defaultTheme,
              textStyle: const TerminalStyle(fontSize: 13),
              // The soft keyboard goes through TerminalInput.
              hardwareKeyboardOnly: true,
              onTapUp: (_, _) => _inputKey.currentState?.showKeyboard(),
              autoResize: true,
              autofocus: false,
              focusNode: _terminalFocusNode,
              padding: const EdgeInsets.all(6),
            ),
          ),
        ),
        TerminalKeyBar(
          ctrlSticky: termState.ctrlSticky,
          enabled: !activeTab.exited && connected,
          onToggleCtrl: controller.toggleCtrlSticky,
          onKey: (key) {
            controller.sendSpecialKey(key);
            _inputKey.currentState?.reset();
          },
          onCtrlC: () {
            controller.sendCtrlC();
            _inputKey.currentState?.reset();
          },
          onPaste: _paste,
          onQuickCommands: _openQuickCommands,
        ),
      ],
    );
  }
}

class _TabBarStrip extends StatelessWidget {
  const _TabBarStrip({
    required this.tabs,
    required this.activeId,
    required this.canAdd,
    required this.onSelect,
    required this.onClose,
    required this.onAdd,
  });

  final List<TerminalTabState> tabs;
  final String activeId;
  final bool canAdd;
  final ValueChanged<String> onSelect;
  final ValueChanged<TerminalTabState> onClose;
  final VoidCallback onAdd;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Material(
      color: colors.surfaceContainerLow,
      child: SizedBox(
        height: 44,
        child: Row(
          children: [
            Expanded(
              child: ListView.builder(
                scrollDirection: Axis.horizontal,
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
                itemCount: tabs.length,
                itemBuilder: (context, index) {
                  final tab = tabs[index];
                  final selected = tab.terminalId == activeId;
                  return Padding(
                    padding: const EdgeInsets.only(right: 6),
                    child: Material(
                      color: selected
                          ? colors.primaryContainer
                          : colors.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(8),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(8),
                        onTap: () => onSelect(tab.terminalId),
                        child: Padding(
                          padding: const EdgeInsets.only(left: 10, right: 4),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              if (tab.exited) ...[
                                Icon(
                                  Icons.stop_circle_outlined,
                                  size: 14,
                                  color: colors.onSurfaceVariant,
                                ),
                                const SizedBox(width: 4),
                              ],
                              Text(
                                folderName(tab.cwd),
                                style: theme.textTheme.labelMedium?.copyWith(
                                  color: selected
                                      ? colors.onPrimaryContainer
                                      : colors.onSurface,
                                ),
                              ),
                              InkWell(
                                borderRadius: BorderRadius.circular(12),
                                onTap: () => onClose(tab),
                                child: Padding(
                                  padding: const EdgeInsets.all(4),
                                  child: Icon(
                                    Icons.close,
                                    size: 16,
                                    color: selected
                                        ? colors.onPrimaryContainer
                                        : colors.onSurfaceVariant,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            IconButton(
              tooltip: S.terminalNewTab,
              icon: const Icon(Icons.add),
              onPressed: canAdd ? onAdd : null,
            ),
          ],
        ),
      ),
    );
  }
}

class _UnsupportedView extends StatelessWidget {
  const _UnsupportedView({required this.showWarningInline});

  final bool showWarningInline;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        Icon(Icons.phone_android_outlined, size: 56, color: theme.colorScheme.outline),
        const SizedBox(height: 16),
        Text(
          S.terminalNeedsAndroid11,
          style: theme.textTheme.titleLarge,
          textAlign: TextAlign.center,
        ),
        if (showWarningInline) ...[
          const SizedBox(height: 20),
          const TerminalWarningCard(),
        ],
        const SizedBox(height: 20),
        const TerminalBiometricNotice(),
      ],
    );
  }
}

class _FeatureOffView extends StatelessWidget {
  const _FeatureOffView({required this.showWarningInline});

  final bool showWarningInline;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        Icon(Icons.lock_outline, size: 56, color: colors.outline),
        const SizedBox(height: 16),
        Text(
          S.terminalFeatureOffTitle,
          style: theme.textTheme.titleLarge,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 12),
        Text(
          S.terminalFeatureOffBody,
          style: theme.textTheme.bodyMedium,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 12),
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: colors.surfaceContainerHighest,
            borderRadius: BorderRadius.circular(8),
          ),
          child: SelectableText(
            S.terminalFeatureOffCommand,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
          ),
        ),
        if (showWarningInline) ...[
          const SizedBox(height: 20),
          const TerminalWarningCard(),
        ],
        const SizedBox(height: 20),
        const TerminalBiometricNotice(),
      ],
    );
  }
}

class _LockedView extends StatelessWidget {
  const _LockedView({
    required this.message,
    required this.errorText,
    required this.unlocking,
    required this.connected,
    required this.showWarningInline,
    required this.onUnlock,
  });

  final String message;
  final String? errorText;
  final bool unlocking;
  final bool connected;
  final bool showWarningInline;
  final VoidCallback onUnlock;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        if (showWarningInline) ...[
          const TerminalWarningCard(),
          const SizedBox(height: 20),
        ],
        Icon(Icons.fingerprint, size: 64, color: colors.primary),
        const SizedBox(height: 16),
        Text(
          S.terminalLockTitle,
          style: theme.textTheme.titleLarge,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 8),
        Text(
          message,
          style: theme.textTheme.bodyMedium,
          textAlign: TextAlign.center,
        ),
        if (errorText != null && errorText != message) ...[
          const SizedBox(height: 12),
          Text(
            errorText!,
            style: theme.textTheme.bodyMedium?.copyWith(color: colors.error),
            textAlign: TextAlign.center,
          ),
        ],
        const SizedBox(height: 24),
        FilledButton.icon(
          key: const ValueKey('terminal-unlock-button'),
          onPressed: connected && !unlocking ? onUnlock : null,
          icon: unlocking
              ? const SizedBox.square(
                  dimension: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.lock_open),
          label: Text(unlocking ? S.terminalUnlocking : S.terminalUnlock),
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
        ),
        const SizedBox(height: 24),
        const TerminalBiometricNotice(),
      ],
    );
  }
}
