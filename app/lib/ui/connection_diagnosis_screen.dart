/// Live diagnosis screen showing the five-step chain from phone to bridge.
library;

import 'package:flutter/material.dart' hide StepState;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/bridge_client.dart';
import '../protocol/connection_diagnosis.dart';
import '../state/providers.dart';

class ConnectionDiagnosisScreen extends ConsumerWidget {
  const ConnectionDiagnosisScreen({super.key});

  Future<void> _repair(BuildContext context, WidgetRef ref) async {
    await ref.read(pairingProvider.notifier).forget();
    if (context.mounted) Navigator.of(context).popUntil((route) => route.isFirst);
  }

  void _retry(WidgetRef ref, BridgeStatus status) {
    final client = ref.read(bridgeClientProvider);
    final pairing = ref.read(pairingProvider).value;
    if (status.phase == BridgePhase.authFailed && pairing != null) {
      client.connect(pairing);
    } else {
      client.retryNow();
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final theme = Theme.of(context);
    final status = ref.watch(bridgeStatusProvider);
    final pairing = ref.watch(pairingProvider).value;
    final diagnosis = diagnoseConnection(status, pairing: pairing);
    final brokenStep = diagnosis.firstBrokenStep;
    final isIdle = status.phase == BridgePhase.idle && pairing == null;
    final details = diagnosis.technicalDetails;
    final fallbackError = details.isEmpty && (status.error?.isNotEmpty ?? false) ? [status.error!] : const <String>[];
    final allDetails = [...details, ...fallbackError];

    return Scaffold(
      appBar: AppBar(title: const Text(S.diagTitle)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            _SummaryCard(status: status, diagnosis: diagnosis, isIdle: isIdle),
            const SizedBox(height: 16),
            if (!isIdle) ...[
              Text(
                S.diagChainTitle,
                style: theme.textTheme.labelLarge?.copyWith(color: theme.colorScheme.primary),
              ),
              const SizedBox(height: 8),
              for (var i = 0; i < diagnosis.steps.length; i++) ...[
                _ChainStepTile(
                  step: diagnosis.steps[i],
                  highlighted: diagnosis.steps[i].id == brokenStep,
                  diagnosis: diagnosis,
                ),
                if (i < diagnosis.steps.length - 1)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 2),
                    child: Center(
                      child: Icon(Icons.arrow_downward, size: 18, color: theme.colorScheme.outline),
                    ),
                  ),
              ],
              if (!status.isConnected && brokenStep == null) ...[
                const SizedBox(height: 12),
                _ExplanationCard(diagnosis: diagnosis),
              ],
              const SizedBox(height: 16),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed: status.isConnected || pairing == null ? null : () => _retry(ref, status),
                    icon: const Icon(Icons.refresh),
                    label: const Text(S.retry),
                  ),
                  if (status.phase == BridgePhase.authFailed || diagnosis.cause == DiagnosisCause.tokenChanged)
                    OutlinedButton.icon(
                      onPressed: () => _repair(context, ref),
                      icon: const Icon(Icons.qr_code_scanner),
                      label: const Text(S.repair),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              Card(
                clipBehavior: Clip.antiAlias,
                child: ExpansionTile(
                  initiallyExpanded: false,
                  title: const Text(S.diagTechnicalTitle),
                  childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
                  expandedCrossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (allDetails.isEmpty)
                      Text(S.diagNoTechnicalDetail, style: theme.textTheme.bodySmall)
                    else
                      SelectableText(
                        allDetails.join('\n'),
                        style: theme.textTheme.bodySmall?.copyWith(fontFamily: 'monospace'),
                      ),
                  ],
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _SummaryCard extends StatelessWidget {
  const _SummaryCard({required this.status, required this.diagnosis, required this.isIdle});

  final BridgeStatus status;
  final ConnectionDiagnosis diagnosis;
  final bool isIdle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final connected = status.isConnected;
    final connecting = status.phase == BridgePhase.connecting;

    final Color bg;
    final Color fg;
    final IconData icon;
    final String title;
    final String? subtitle;

    if (isIdle) {
      bg = colors.surfaceContainerHighest;
      fg = colors.onSurface;
      icon = Icons.link_off;
      title = S.diagIdleTitle;
      subtitle = S.diagIdleBody;
    } else if (connected) {
      bg = colors.primaryContainer;
      fg = colors.onPrimaryContainer;
      icon = Icons.check_circle_outline;
      title = S.diagConnectedTitle;
      subtitle = status.address?.label ?? S.diagConnectedBody;
    } else {
      bg = colors.errorContainer;
      fg = colors.onErrorContainer;
      icon = diagnosis.cause == DiagnosisCause.tokenChanged ? Icons.key_off : Icons.cloud_off;
      title = S.diagCauseTitle(diagnosis.cause);
      subtitle = connecting ? S.diagConnectingNote : (status.attempt > 0 ? S.diagAttempt(status.attempt) : null);
    }

    return Card(
      color: bg,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          children: [
            Icon(icon, color: fg, size: 28),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: theme.textTheme.titleMedium?.copyWith(color: fg)),
                  if (subtitle != null) Text(subtitle, style: theme.textTheme.bodySmall?.copyWith(color: fg)),
                ],
              ),
            ),
            if (connecting)
              SizedBox.square(
                dimension: 18,
                child: CircularProgressIndicator(strokeWidth: 2, color: fg),
              ),
          ],
        ),
      ),
    );
  }
}

class _ChainStepTile extends StatelessWidget {
  const _ChainStepTile({required this.step, required this.highlighted, required this.diagnosis});

  final DiagnosisStep step;
  final bool highlighted;
  final ConnectionDiagnosis diagnosis;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final (IconData icon, Color accent, Color bg, Color fg) = switch (step.state) {
      StepState.ok => (Icons.check_circle, colors.primary, colors.surfaceContainerLow, colors.onSurface),
      StepState.problem => (
        Icons.error,
        colors.error,
        highlighted ? colors.errorContainer : colors.surfaceContainerLow,
        highlighted ? colors.onErrorContainer : colors.onSurface,
      ),
      StepState.unknown => (Icons.help_outline, colors.outline, colors.surfaceContainerLow, colors.onSurfaceVariant),
    };

    return Container(
      key: ValueKey('diag-step-${step.id.name}'),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: highlighted ? colors.error : colors.outlineVariant,
          width: highlighted ? 2 : 1,
        ),
      ),
      padding: const EdgeInsets.all(12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, color: highlighted ? colors.error : accent, size: 22),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  S.diagStepName(step.id),
                  style: theme.textTheme.titleSmall?.copyWith(
                    color: fg,
                    fontWeight: highlighted ? FontWeight.bold : FontWeight.w500,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                S.diagStepState(step.state),
                style: theme.textTheme.labelMedium?.copyWith(
                  color: highlighted ? colors.error : accent,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
          ),
          if (highlighted) ...[
            const SizedBox(height: 10),
            _DiagnosisDetails(diagnosis: diagnosis, foreground: fg),
          ],
        ],
      ),
    );
  }
}

class _ExplanationCard extends StatelessWidget {
  const _ExplanationCard({required this.diagnosis});

  final ConnectionDiagnosis diagnosis;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      decoration: BoxDecoration(
        color: colors.errorContainer,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: colors.error, width: 2),
      ),
      padding: const EdgeInsets.all(12),
      child: _DiagnosisDetails(diagnosis: diagnosis, foreground: colors.onErrorContainer),
    );
  }
}

class _DiagnosisDetails extends StatelessWidget {
  const _DiagnosisDetails({required this.diagnosis, required this.foreground});

  final ConnectionDiagnosis diagnosis;
  final Color foreground;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final body = theme.textTheme.bodyMedium?.copyWith(color: foreground);
    final label = theme.textTheme.labelLarge?.copyWith(color: foreground);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (diagnosis.certainFindings.isNotEmpty) ...[
          Text(S.diagCertainLabel, style: label),
          const SizedBox(height: 4),
          for (final finding in diagnosis.certainFindings)
            Text(S.diagCertainFinding(finding, diagnosis), style: body),
          const SizedBox(height: 8),
        ],
        if (diagnosis.ambiguous && diagnosis.possibleCauses.isNotEmpty) ...[
          Text(S.diagPossibleLabel, style: label),
          const SizedBox(height: 4),
          for (var i = 0; i < diagnosis.possibleCauses.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: Text('${i + 1}. ${S.diagPossibleCause(diagnosis.possibleCauses[i])}', style: body),
            ),
          const SizedBox(height: 8),
        ],
        Text(S.diagWhatToDoLabel, style: label),
        const SizedBox(height: 4),
        Text(S.diagWhatToDo(diagnosis), style: body),
      ],
    );
  }
}
