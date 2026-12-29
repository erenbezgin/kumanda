/// Pair the phone's terminal unlock key by scanning `kumanda-terminal:1:<key>`
/// with the existing QR scanner or entering it manually.
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/terminal_models.dart';
import '../../state/terminal_controller.dart';
import '../scanner_screen.dart';
import 'terminal_warning.dart';

class TerminalPairingView extends ConsumerStatefulWidget {
  const TerminalPairingView({
    super.key,
    required this.pcPaired,
    required this.invalidated,
    required this.showWarningInline,
    this.errorText,
  });

  final bool pcPaired;
  final bool invalidated;
  final bool showWarningInline;
  final String? errorText;

  @override
  ConsumerState<TerminalPairingView> createState() => _TerminalPairingViewState();
}

class _TerminalPairingViewState extends ConsumerState<TerminalPairingView> {
  final _keyController = TextEditingController();
  bool _obscure = true;
  bool _saving = false;
  String? _inputError;

  @override
  void dispose() {
    _keyController.clear();
    _keyController.dispose();
    super.dispose();
  }

  Future<void> _scan() async {
    final keyBytes = await Navigator.of(context).push<Uint8List>(
      MaterialPageRoute(
        builder: (_) => const ScannerScreen(
          parseCode: parseTerminalKeyQr,
          title: S.terminalScanQrTitle,
          hint: S.terminalScanQrHint,
          invalidCodeMessage: S.terminalInvalidQrCode,
        ),
      ),
    );
    if (keyBytes == null || !mounted) return;
    await _import(keyBytes);
  }

  Future<void> _submitManual() async {
    final Uint8List keyBytes;
    try {
      keyBytes = parseTerminalKeyInput(_keyController.text);
    } on FormatException {
      setState(() => _inputError = S.terminalInvalidQrCode);
      return;
    }
    setState(() => _inputError = null);
    await _import(keyBytes);
  }

  Future<void> _import(Uint8List keyBytes) async {
    setState(() => _saving = true);
    try {
      final ok = await ref.read(terminalControllerProvider.notifier).importKey(keyBytes);
      if (ok && mounted) {
        _keyController.clear();
      }
    } finally {
      keyBytes.fillRange(0, keyBytes.length, 0);
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        if (widget.invalidated) ...[
          Card(
            color: colors.errorContainer,
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Text(
                S.terminalKeyInvalidated,
                style: theme.textTheme.bodyMedium?.copyWith(color: colors.onErrorContainer),
              ),
            ),
          ),
          const SizedBox(height: 16),
        ],
        if (widget.showWarningInline) ...[
          const TerminalWarningCard(),
          const SizedBox(height: 16),
        ],
        Icon(Icons.vpn_key_outlined, size: 56, color: colors.primary),
        const SizedBox(height: 16),
        Text(
          S.terminalNotPairedTitle,
          style: theme.textTheme.titleLarge,
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 8),
        Text(
          S.terminalNotPairedBody,
          style: theme.textTheme.bodyMedium,
          textAlign: TextAlign.center,
        ),
        if (!widget.pcPaired) ...[
          const SizedBox(height: 12),
          SelectableText(
            S.terminalFeatureOffCommand,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
          ),
        ],
        const SizedBox(height: 24),
        FilledButton.icon(
          onPressed: _saving ? null : _scan,
          icon: const Icon(Icons.qr_code_scanner),
          label: const Text(S.scanQr),
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
        ),
        const SizedBox(height: 24),
        Row(
          children: [
            const Expanded(child: Divider()),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              child: Text(S.orTypeIt, style: theme.textTheme.bodySmall),
            ),
            const Expanded(child: Divider()),
          ],
        ),
        const SizedBox(height: 24),
        TextField(
          controller: _keyController,
          obscureText: _obscure,
          autocorrect: false,
          enableSuggestions: false,
          decoration: InputDecoration(
            labelText: S.terminalKeyLabel,
            helperText: S.terminalKeyHelper,
            errorText: _inputError,
            errorMaxLines: 2,
            suffixIcon: IconButton(
              tooltip: _obscure ? S.terminalShowKey : S.terminalHideKey,
              icon: Icon(_obscure ? Icons.visibility : Icons.visibility_off),
              onPressed: () => setState(() => _obscure = !_obscure),
            ),
          ),
          onChanged: (_) {
            if (_inputError != null) setState(() => _inputError = null);
          },
          onSubmitted: (_) => _submitManual(),
        ),
        if (widget.errorText != null) ...[
          const SizedBox(height: 12),
          Text(
            widget.errorText!,
            style: theme.textTheme.bodyMedium?.copyWith(color: colors.error),
            textAlign: TextAlign.center,
          ),
        ],
        const SizedBox(height: 16),
        OutlinedButton(
          onPressed: _saving ? null : _submitManual,
          style: OutlinedButton.styleFrom(minimumSize: const Size.fromHeight(48)),
          child: const Text(S.terminalSaveKey),
        ),
        const SizedBox(height: 24),
        const TerminalBiometricNotice(),
      ],
    );
  }
}
