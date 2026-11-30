/// What an edit will change, the same way for every agent: Claude's
/// Edit/MultiEdit/Write input, Codex's patch, and the ACP diffs of agy and
/// Gemini CLI all become colored line diffs.
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../l10n/strings.dart';
import '../../protocol/git_models.dart';
import '../../protocol/models.dart';

class EditPreview {
  const EditPreview(this.path, this.lines);

  final String? path;
  final List<DiffLine> lines;
}

/// Longest-common-subsequence line diff; for very large inputs, old then new.
List<DiffLine> lineDiff(String? oldText, String newText) {
  final a = oldText == null || oldText.isEmpty ? const <String>[] : oldText.split('\n');
  final b = newText.isEmpty ? const <String>[] : newText.split('\n');
  if (a.length * b.length > 250000) {
    return [
      for (final line in a) DiffLine(DiffLineKind.removed, line),
      for (final line in b) DiffLine(DiffLineKind.added, line),
    ];
  }
  final table = List.generate(a.length + 1, (_) => List<int>.filled(b.length + 1, 0));
  for (var i = a.length - 1; i >= 0; i--) {
    for (var j = b.length - 1; j >= 0; j--) {
      table[i][j] = a[i] == b[j] ? table[i + 1][j + 1] + 1 : math.max(table[i + 1][j], table[i][j + 1]);
    }
  }
  final lines = <DiffLine>[];
  var i = 0;
  var j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] == b[j]) {
      lines.add(DiffLine(DiffLineKind.context, a[i]));
      i++;
      j++;
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      lines.add(DiffLine(DiffLineKind.removed, a[i++]));
    } else {
      lines.add(DiffLine(DiffLineKind.added, b[j++]));
    }
  }
  while (i < a.length) {
    lines.add(DiffLine(DiffLineKind.removed, a[i++]));
  }
  while (j < b.length) {
    lines.add(DiffLine(DiffLineKind.added, b[j++]));
  }
  return lines;
}

/// A unified diff (Codex) as lines; text without hunks counts as all new.
List<DiffLine> _unified(String diff) {
  final start = diff.indexOf('@@');
  if (start < 0) return lineDiff(null, diff);
  return parseDiffLines(diff.substring(start));
}

/// Every file change [call] describes, or an empty list when it is not an edit.
List<EditPreview> editPreviews(ToolCall call) {
  if (call.diffs.isNotEmpty) {
    return [for (final diff in call.diffs) EditPreview(diff.path, lineDiff(diff.oldText, diff.newText))];
  }
  final input = call.rawInput;
  final path = input['file_path'] ?? input['notebook_path'] ?? input['path'];
  final filePath = path is String ? path : null;
  final changes = input['changes'];
  if (changes is List && changes.isNotEmpty) {
    return [
      for (final change in changes)
        if (change is Map && change['diff'] is String)
          EditPreview(change['path'] is String ? change['path'] as String : null, _unified(change['diff'] as String)),
    ];
  }
  final newString = input['new_string'];
  if (newString is String) {
    final oldString = input['old_string'];
    return [EditPreview(filePath, lineDiff(oldString is String ? oldString : null, newString))];
  }
  final edits = input['edits'];
  if (edits is List && edits.isNotEmpty) {
    return [
      for (final edit in edits)
        if (edit is Map && edit['new_string'] is String)
          EditPreview(
            filePath,
            lineDiff(edit['old_string'] is String ? edit['old_string'] as String : null, edit['new_string'] as String),
          ),
    ];
  }
  final content = input['content'];
  if (content is String && call.kind == ToolKind.edit && filePath != null) {
    return [EditPreview(filePath, lineDiff(null, content))];
  }
  return const [];
}

const _addedColor = Color(0xFF3FB950);
const _removedColor = Color(0xFFF85149);

/// A small diff for cards: changed lines with a little context, foldable.
class CompactDiff extends StatefulWidget {
  const CompactDiff({super.key, required this.previews, this.maxLines = 14});

  final List<EditPreview> previews;
  final int maxLines;

  @override
  State<CompactDiff> createState() => _CompactDiffState();
}

class _CompactDiffState extends State<CompactDiff> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final rows = <Widget>[];
    var total = 0;
    for (final preview in widget.previews) {
      if (preview.path != null) {
        rows.add(Padding(
          padding: const EdgeInsets.only(top: 4, bottom: 2),
          child: Text(preview.path!.replaceAll('\\', '/').split('/').last,
              style: theme.textTheme.labelMedium?.copyWith(fontWeight: FontWeight.bold)),
        ));
      }
      for (final line in preview.lines) {
        total++;
        if (!_expanded && total > widget.maxLines) continue;
        rows.add(_row(theme, line));
      }
    }
    final hidden = total - widget.maxLines;
    return Container(
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(8),
      ),
      padding: const EdgeInsets.all(8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: rows),
          ),
          if (!_expanded && hidden > 0)
            TextButton(
              onPressed: () => setState(() => _expanded = true),
              child: Text('${S.moreLines(hidden)} · ${S.showAll}'),
            ),
        ],
      ),
    );
  }

  Widget _row(ThemeData theme, DiffLine line) {
    final (Color background, String marker) = switch (line.kind) {
      DiffLineKind.added => (_addedColor.withValues(alpha: 0.18), '+'),
      DiffLineKind.removed => (_removedColor.withValues(alpha: 0.18), '-'),
      DiffLineKind.hunk => (const Color(0xFF6E9BF7).withValues(alpha: 0.12), ''),
      _ => (Colors.transparent, ' '),
    };
    final text = line.kind == DiffLineKind.hunk ? line.text : '$marker ${line.text}';
    return Container(
      color: background,
      padding: const EdgeInsets.symmetric(horizontal: 4),
      child: Text(text, softWrap: false, style: const TextStyle(fontFamily: 'monospace', fontSize: 12.5)),
    );
  }
}
