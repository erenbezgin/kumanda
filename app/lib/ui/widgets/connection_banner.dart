/// A strip at the top of a screen while the bridge is not connected.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../l10n/strings.dart';
import '../../protocol/bridge_client.dart';
import '../../protocol/pairing.dart';
import '../../state/providers.dart';

/// What to check while the bridge cannot be reached.
List<String> connectionHints(BridgeStatus status, Pairing? pairing) {
  if (status.phase != BridgePhase.waiting) return const [];
  final error = status.error ?? '';
  final tailscale = pairing?.hasTailscale ?? false;
  return [
    if (tailscale && error.contains('status code: 403')) S.tailscaleForbidden else if (tailscale) S.tailscaleHint,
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
    return Material(
      color: failed || waiting ? colors.errorContainer : colors.surfaceContainerHighest,
      child: SafeArea(
        top: false,
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
          child: Row(
            children: [
              Icon(icon, color: foreground),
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
              if (waiting)
                TextButton(
                  onPressed: () => ref.read(bridgeClientProvider).retryNow(),
                  child: const Text(S.retryNow),
                )
              else if (failed)
                TextButton(
                  onPressed: () => ref.read(pairingProvider.notifier).forget(),
                  child: const Text(S.repair),
                )
              else
                const Padding(
                  padding: EdgeInsets.all(12),
                  child: SizedBox.square(dimension: 18, child: CircularProgressIndicator(strokeWidth: 2)),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
