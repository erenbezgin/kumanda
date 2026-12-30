/// A Claude Code conversation held on the PC itself (desktop app, terminal,
/// IDE), as the bridge shows it: `conversations/list` and `conversations/read`.
library;

import 'json.dart';

class PcConversation {
  const PcConversation({
    required this.id,
    required this.title,
    required this.cwd,
    this.updatedAt,
    this.active = false,
  });

  factory PcConversation.fromJson(Json json) => PcConversation(
    id: reqString(json, 'conversationId'),
    title: optString(json, 'title') ?? '',
    cwd: optString(json, 'cwd') ?? '',
    updatedAt: optTime(json, 'updatedAt'),
    active: optBool(json, 'active') ?? false,
  );

  final String id;
  final String title;
  final String cwd;
  final DateTime? updatedAt;

  /// Written to in the last two minutes.
  final bool active;
}

enum ConversationRole { user, agent, tool }

class ConversationItem {
  const ConversationItem({required this.id, required this.role, required this.text, this.tool, this.ts, this.voice = false});

  /// Null for a role this app version does not know.
  static ConversationItem? tryParse(Json json) {
    final role = ConversationRole.values.asNameMap()[optString(json, 'role')];
    final id = optString(json, 'id');
    if (role == null || id == null) return null;
    return ConversationItem(
      id: id,
      role: role,
      text: optString(json, 'text') ?? '',
      tool: optString(json, 'tool'),
      ts: optTime(json, 'ts'),
      voice: optBool(json, 'voice') ?? false,
    );
  }

  final String id;
  final ConversationRole role;
  final String text;
  final String? tool;
  final DateTime? ts;

  /// Said on a voice call.
  final bool voice;
}

class ConversationPage {
  const ConversationPage({
    required this.info,
    required this.items,
    required this.start,
    required this.end,
    required this.hasMore,
  });

  factory ConversationPage.fromJson(Json json) => ConversationPage(
    info: PcConversation.fromJson(json),
    items: [
      for (final item in optList(json, 'items'))
        if (item is Json) ?ConversationItem.tryParse(item),
    ],
    start: optInt(json, 'start') ?? 0,
    end: optInt(json, 'end') ?? 0,
    hasMore: optBool(json, 'hasMore') ?? false,
  );

  final PcConversation info;
  final List<ConversationItem> items;

  /// Pass as `before` for the page that comes before this one.
  final int start;

  /// Pass as `after` for what was written since.
  final int end;
  final bool hasMore;
}
