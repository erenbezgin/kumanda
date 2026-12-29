/// A strip at the top of a screen while the bridge is not connected.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/bridge_client.dart';
import '../../protocol/connection_diagnosis.dart';
import '../../protocol/pairing.dart';
import '../../state/providers.dart';
import '../connection_diagnosis_screen.dart';

/// What to check while the bridge cannot be reached.
List<String> connectionHints(BridgeStatus status, Pairing? pairing) {
  if (status.phase != BridgePhase.waiting) return const [];
  final error = status.error ?? '';
  final diagnosis = diagnoseConnection(status, pairing: pairing);
  final tailscale = pairing?.hasTailscale ?? false;
  final forbidden = diagnosis.cause == DiagnosisCause.accountRefused || error.contains('status code: 403');
  return [
    if (tailscale && forbidden) S.tailscaleForbidden else if (tailscale) S.tailscaleHint,
    S.connectionHelp,
  ];
}

class ConnectionBanner extends ConsumerWidget {
  const ConnectionBanner({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(bridgeStatusProvider);
    final hints = connectionHints(status, ref.watch(pairingProvider).value);
    if (status.phase == BridgePhase.connected || status.phase == BridgePhase.idle) {
      return const SizedBox.shrink();
    }
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final failed = status.phase == BridgePhase.authFailed;
    final waiting = status.phase == BridgePhase.waiting;
    final (IconData icon, String text) = switch (status.phase) {
      BridgePhase.authFailed => (Icons.key_off, S.statusAuthFailed),
      BridgePhase.waiting => (Icons.cloud_off, S.statusWaiting),
      _ => (Icons.sync, S.statusConnecting),
    };
    final foreground = failed || waiting ? colors.onErrorContainer : colors.onSurface;
    final small = theme.textTheme.bodySmall?.copyWith(color: foreground);
    final buttonStyle = TextButton.styleFrom(foregroundColor: foreground);
    return Material(
      color: failed || waiting ? colors.errorContainer : colors.surfaceContainerHighest,
      child: SafeArea(
        top: false,
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 10, 8, 4),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            mainAxisSize: MainAxisSize.min,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Icon(icon, color: foreground),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(text, style: theme.textTheme.bodyMedium?.copyWith(color: foreground)),
                        for (final hint in hints) Text(hint, style: small),
                        if (status.error case final error? when error.isNotEmpty)
                          Text(S.technicalDetail(error), style: small, maxLines: 2, overflow: TextOverflow.ellipsis),
                      ],
                    ),
                  ),
                  if (!waiting && !failed)
                    const Padding(
                      padding: EdgeInsets.all(8),
                      child: SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2)),
                    ),
                ],
              ),
              Align(
                alignment: AlignmentDirectional.centerEnd,
                child: Wrap(
                  spacing: 4,
                  children: [
                    TextButton(
                      style: buttonStyle,
                      onPressed: () => Navigator.of(context).push(
                        MaterialPageRoute<void>(builder: (_) => const ConnectionDiagnosisScreen()),
                      ),
                      child: const Text(S.whyButton),
                    ),
                    if (waiting)
                      TextButton(
                        style: buttonStyle,
                        onPressed: () => ref.read(bridgeClientProvider).retryNow(),
                        child: const Text(S.retryNow),
                      )
                    else if (failed)
                      TextButton(
                        style: buttonStyle,
                        onPressed: () => ref.read(pairingProvider.notifier).forget(),
                        child: const Text(S.repair),
                      ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
