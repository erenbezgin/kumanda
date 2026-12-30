/// A colored, line-numbered view of one file's diff hunks, and the small
/// pieces the change lists share (+/- counts, change kind icons).
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/git_models.dart';
import '../theme.dart';

const _added = Color(0xFF3FB950);
const _removed = Color(0xFFF85149);
const _hunk = Color(0xFF6E9BF7);
const _mono = TextStyle(fontFamily: 'monospace', fontSize: 12.5, height: 1.35);

/// "+12 −3" in green and red.
class LineCounts extends StatelessWidget {
  const LineCounts({super.key, required this.additions, required this.deletions, this.binary = false});

  final int additions;
  final int deletions;
  final bool binary;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.labelMedium;
    final colors = StatusColors.of(context);
    if (binary) return Text('bin', style: style);
    return Text.rich(
      TextSpan(
        children: [
          TextSpan(
            text: '+$additions',
            style: style?.copyWith(color: colors.done.text),
          ),
          const TextSpan(text: ' '),
          TextSpan(
            text: '−$deletions',
            style: style?.copyWith(color: colors.failed.text),
          ),
        ],
      ),
    );
  }
}

/// Icon and color for a change kind (`modified`, `added`, ...).
({IconData icon, Color color}) changeKindStyle(String kind, {Brightness brightness = Brightness.dark}) {
  final style = _changeKindStyle(kind);
  if (brightness == Brightness.dark) return style;
  return (icon: style.icon, color: Color.lerp(style.color, Colors.black, 0.4)!); // too pale on white
}

({IconData icon, Color color}) _changeKindStyle(String kind) => switch (kind) {
  'added' || 'untracked' => (icon: Icons.add_box_outlined, color: _added),
  'deleted' => (icon: Icons.indeterminate_check_box_outlined, color: _removed),
  'renamed' || 'copied' => (icon: Icons.drive_file_move_outline, color: _hunk),
  'conflicted' => (icon: Icons.warning_amber_rounded, color: Colors.orange),
  _ => (icon: Icons.edit_note, color: Colors.amber),
};

/// The lines of [patch], lazily built, with old/new line numbers.
/// Long lines scroll sideways together with the whole diff.
class DiffLinesView extends StatelessWidget {
  const DiffLinesView({super.key, required this.patch});

  final String patch;

  @override
  Widget build(BuildContext context) {
    final lines = parseDiffLines(patch);
    final theme = Theme.of(context);
    final longest = lines.fold<int>(0, (n, line) => math.max(n, line.text.length));
    final digits = math.max(
      3,
      lines.fold<int>(0, (n, l) => math.max(n, math.max(l.oldLine ?? 0, l.newLine ?? 0))).toString().length,
    );
    final charWidth = _mono.fontSize! * 0.62;
    final gutter = charWidth * (digits * 2 + 3) + 12;
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = math.max(constraints.maxWidth, math.min(gutter + charWidth * (longest + 2), 6000.0));
        return SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: SizedBox(
            width: width,
            child: ListView.builder(
              itemCount: lines.length,
              itemBuilder: (context, index) => _DiffLineRow(lines[index], digits: digits, theme: theme),
            ),
          ),
        );
      },
    );
  }
}

class _DiffLineRow extends StatelessWidget {
  const _DiffLineRow(this.line, {required this.digits, required this.theme});

  final DiffLine line;
  final int digits;
  final ThemeData theme;

  @override
  Widget build(BuildContext context) {
    final muted = theme.colorScheme.onSurfaceVariant;
    final (background, marker, color) = switch (line.kind) {
      DiffLineKind.added => (_added.withValues(alpha: 0.16), '+', theme.colorScheme.onSurface),
      DiffLineKind.removed => (_removed.withValues(alpha: 0.16), '-', theme.colorScheme.onSurface),
      DiffLineKind.hunk => (_hunk.withValues(alpha: 0.12), '', StatusColors.of(context).working.text),
      DiffLineKind.note => (Colors.transparent, '', muted),
      DiffLineKind.context => (Colors.transparent, ' ', theme.colorScheme.onSurface),
    };
    String number(int? value) => (value?.toString() ?? '').padLeft(digits);
    final showNumbers = line.kind != DiffLineKind.hunk && line.kind != DiffLineKind.note;
    return Container(
      color: background,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      child: Text.rich(
        TextSpan(
          children: [
            if (showNumbers)
              TextSpan(
                text: '${number(line.oldLine)} ${number(line.newLine)} ',
                style: _mono.copyWith(color: muted),
              ),
            if (showNumbers)
              TextSpan(
                text: '$marker ',
                style: _mono.copyWith(color: color.withValues(alpha: 0.8)),
              ),
            TextSpan(
              text: line.text,
              style: _mono.copyWith(color: color),
            ),
          ],
        ),
        softWrap: false,
      ),
    );
  }
}

/// What to show instead of hunks: binary file, no text change, or left out.
class DiffPlaceholder extends StatelessWidget {
  const DiffPlaceholder({super.key, required this.file, this.onLoad});

  final GitDiffFile file;
  final VoidCallback? onLoad;

  @override
  Widget build(BuildContext context) {
    final String text;
    if (file.blocked != null) {
      text = S.secretFileHidden;
    } else if (file.binary) {
      text = S.binaryFile;
    } else if (file.patch == null && file.truncated) {
      text = S.patchOmitted;
    } else {
      text = S.noTextChanges;
    }
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(text, textAlign: TextAlign.center),
            if (onLoad != null && file.blocked == null && file.patch == null && file.truncated && !file.binary)
              TextButton(onPressed: onLoad, child: const Text(S.loadPatch)),
          ],
        ),
      ),
    );
  }
}
