/// Typed views of the bridge protocol objects (bridge/SCHEMA.md §2-§4).
///
/// Names follow ACP like the bridge does. Parsing is strict for identifiers
/// the app cannot work without and lenient for everything else.
library;

import 'file_models.dart';
import 'json.dart';

// ------------------------------------------------------------------ sessions

enum SessionState {
  starting,
  idle,
  running,
  closed,
  unknown;

  static SessionState parse(Object? value) => switch (value) {
    'starting' => starting,
    'idle' => idle,
    'running' => running,
    'closed' => closed,
    _ => unknown,
  };
}

/// A session's approval mode: `ask` (default), `edits` or `all`, and how long it lasts.
class ApprovalModeInfo {
  const ApprovalModeInfo({this.mode = ask, this.duration, this.expiresAt});

  static const ask = 'ask';
  static const edits = 'edits';
  static const all = 'all';
  static const none = ApprovalModeInfo();

  factory ApprovalModeInfo.fromJson(Json? json) => json == null
      ? none
      : ApprovalModeInfo(
          mode: optString(json, 'mode') ?? ask,
          duration: optString(json, 'duration'),
          expiresAt: optTime(json, 'expiresAt'),
        );

  final String mode;

  /// `turn`, `30m` or `session`; null for `ask`.
  final String? duration;
  final DateTime? expiresAt;

  bool get isAuto => mode != ask;
}

/// Whether the PC has a verification check command defined for a session's folder.
class VerificationInfo {
  const VerificationInfo({this.defined = false});

  static const none = VerificationInfo();

  factory VerificationInfo.fromJson(Json? json) =>
      json == null ? none : VerificationInfo(defined: optBool(json, 'defined') ?? false);

  final bool defined;
}

/// How a session's last finished turn went (`lastTurn`).
class LastTurn {
  const LastTurn({required this.status, this.endedAt, this.durationMs, this.changedFiles = 0, this.verification});

  static LastTurn? fromJson(Json? json) => json == null
      ? null
      : LastTurn(
          status: TurnStatus.parse(json['status']),
          endedAt: optTime(json, 'endedAt'),
          durationMs: optInt(json, 'durationMs'),
          changedFiles: optInt(json, 'changedFiles') ?? 0,
          verification: json['verification'] == null ? null : VerificationState.parse(json['verification']),
        );

  final TurnStatus status;
  final DateTime? endedAt;
  final int? durationMs;
  final int changedFiles;

  /// Of the check that ran after this turn; null when none did.
  final VerificationState? verification;

  LastTurn withVerification(VerificationState state) => LastTurn(
    status: status,
    endedAt: endedAt,
    durationMs: durationMs,
    changedFiles: changedFiles,
    verification: state,
  );
}

class SessionInfo {
  const SessionInfo({
    required this.sessionId,
    required this.agent,
    required this.cwd,
    required this.state,
    this.createdAt,
    this.closedAt,
    this.closeReason,
    this.agentSessionId,
    this.backend,
    this.model,
    this.effort,
    this.approvalMode = ApprovalModeInfo.none,
    this.verification = VerificationInfo.none,
    this.title,
    this.lastTurn,
  });

  factory SessionInfo.fromJson(Json json) => SessionInfo(
    sessionId: reqString(json, 'sessionId'),
    agent: optString(json, 'agent') ?? 'claude',
    cwd: optString(json, 'cwd') ?? '',
    state: SessionState.parse(json['state']),
    createdAt: optTime(json, 'createdAt'),
    closedAt: optTime(json, 'closedAt'),
    closeReason: optString(json, 'closeReason'),
    agentSessionId: optString(json, 'agentSessionId'),
    backend: optString(json, 'backend'),
    model: optString(json, 'model'),
    effort: optString(json, 'effort'),
    approvalMode: ApprovalModeInfo.fromJson(optJson(json, 'approvalMode')),
    verification: VerificationInfo.fromJson(optJson(json, 'verification')),
    title: optString(json, 'title'),
    lastTurn: LastTurn.fromJson(optJson(json, 'lastTurn')),
  );

  final String sessionId;
  final String agent;
  final String cwd;
  final SessionState state;
  final DateTime? createdAt;
  final DateTime? closedAt;
  final String? closeReason;
  final String? agentSessionId;

  /// The program that runs the agent (`antigravity`), when the bridge said.
  final String? backend;

  /// The chosen model, or the one the agent reported; null: the CLI's default.
  final String? model;
  final String? effort;
  final ApprovalModeInfo approvalMode;
  final VerificationInfo verification;

  /// The first thing asked for, on one line; null before that.
  final String? title;
  final LastTurn? lastTurn;

  bool get isOpen => state != SessionState.closed;

  SessionInfo copyWith({
    String? agent,
    String? cwd,
    SessionState? state,
    DateTime? closedAt,
    String? closeReason,
    String? backend,
    String? model,
    String? effort,
    ApprovalModeInfo? approvalMode,
    VerificationInfo? verification,
    String? title,
    LastTurn? lastTurn,
  }) => SessionInfo(
    sessionId: sessionId,
    agent: agent ?? this.agent,
    cwd: cwd ?? this.cwd,
    state: state ?? this.state,
    createdAt: createdAt,
    closedAt: closedAt ?? this.closedAt,
    closeReason: closeReason ?? this.closeReason,
    agentSessionId: agentSessionId,
    backend: backend ?? this.backend,
    model: model ?? this.model,
    effort: effort ?? this.effort,
    approvalMode: approvalMode ?? this.approvalMode,
    verification: verification ?? this.verification,
    title: title ?? this.title,
    lastTurn: lastTurn ?? this.lastTurn,
  );
}

// -------------------------------------------------------------------- agents

enum AgentAvailability {
  available,
  notInstalled,
  notLoggedIn,
  unknown;

  static AgentAvailability parse(Object? value) => switch (value) {
    'available' => available,
    'not_installed' => notInstalled,
    'not_logged_in' => notLoggedIn,
    _ => unknown,
  };
}

/// A model a backend offers (`backends[].models[]`), with the efforts it takes.
class ModelChoice {
  const ModelChoice({required this.id, required this.name, this.description = '', this.efforts = const [], this.defaultEffort});

  static ModelChoice? fromJson(Object? value) {
    if (value is! Json || value['id'] is! String) return null;
    final id = value['id']! as String;
    return ModelChoice(
      id: id,
      name: optString(value, 'name') ?? id,
      description: optString(value, 'description') ?? '',
      efforts: [for (final effort in optList(value, 'efforts')) if (effort is String) effort],
      defaultEffort: optString(value, 'defaultEffort'),
    );
  }

  final String id;
  final String name;
  final String description;

  /// Reasoning levels, lowest first; empty when the model has no setting.
  final List<String> efforts;
  final String? defaultEffort;
}

/// One program that runs an agent (Gemini: Gemini CLI or Antigravity), and its models.
class AgentBackend {
  const AgentBackend({
    required this.id,
    required this.title,
    required this.availability,
    this.message = '',
    this.models = const [],
    this.defaultModel,
    this.modelsFromCli = false,
  });

  static AgentBackend? fromJson(Object? value) {
    if (value is! Json || value['id'] is! String) return null;
    final id = value['id']! as String;
    return AgentBackend(
      id: id,
      title: optString(value, 'title') ?? id,
      availability: AgentAvailability.parse(value['status']),
      message: optString(value, 'message') ?? '',
      models: [for (final model in optList(value, 'models')) ?ModelChoice.fromJson(model)],
      defaultModel: optString(value, 'defaultModel'),
      modelsFromCli: optString(value, 'modelsSource') == 'cli',
    );
  }

  final String id;
  final String title;
  final AgentAvailability availability;
  final String message;
  final List<ModelChoice> models;

  /// The backend's own default model, when known.
  final String? defaultModel;

  /// The list came from the CLI itself rather than the bridge's known list.
  final bool modelsFromCli;

  bool get isAvailable => availability == AgentAvailability.available;

  ModelChoice? model(String? id) {
    for (final model in models) {
      if (model.id == id) return model;
    }
    return null;
  }

  /// Efforts to offer for [modelId]; for the default model, those every model takes.
  List<String> effortsFor(String? modelId) {
    final chosen = model(modelId ?? defaultModel);
    if (chosen != null) return chosen.efforts;
    final withEfforts = [for (final m in models) if (m.efforts.isNotEmpty) m.efforts];
    if (withEfforts.isEmpty || withEfforts.length != models.length) return const [];
    return [for (final effort in withEfforts.first) if (withEfforts.every((e) => e.contains(effort))) effort];
  }
}

/// One entry of `initialize.agents`: an agent the bridge knows and whether it can run.
class AgentInfo {
  const AgentInfo({
    required this.id,
    required this.title,
    required this.availability,
    this.message = '',
    this.backends = const [],
    this.defaultBackend,
    this.approvalModes = const [ApprovalModeInfo.ask],
  });

  /// Accepts the object form and, from older bridges, a bare agent id.
  static AgentInfo? fromJson(Object? value) {
    if (value is String) return AgentInfo(id: value, title: value, availability: AgentAvailability.available);
    if (value is! Json || value['id'] is! String) return null;
    final id = value['id']! as String;
    return AgentInfo(
      id: id,
      title: optString(value, 'title') ?? id,
      availability: AgentAvailability.parse(value['status']),
      message: optString(value, 'message') ?? '',
      backends: [for (final backend in optList(value, 'backends')) ?AgentBackend.fromJson(backend)],
      defaultBackend: optString(value, 'defaultBackend'),
      approvalModes: [
        for (final mode in optList(value, 'approvalModes'))
          if (mode is String) mode,
      ].ifEmpty(const [ApprovalModeInfo.ask]),
    );
  }

  final String id;
  final String title;
  final AgentAvailability availability;

  /// Why it cannot run (or "Hazır"), in the bridge's words.
  final String message;
  final List<AgentBackend> backends;
  final String? defaultBackend;

  /// Approval modes a session of this agent may use (Codex never gets `all`).
  final List<String> approvalModes;

  bool get isAvailable => availability == AgentAvailability.available;

  /// The named backend, else the default one; null when the bridge lists none.
  AgentBackend? backend([String? id]) {
    for (final backend in backends) {
      if (backend.id == (id ?? defaultBackend)) return backend;
    }
    return id == null && backends.isNotEmpty ? backends.first : null;
  }
}

/// An IDE the bridge found on the PC (`initialize.ides`).
class IdeInfo {
  const IdeInfo({required this.id, required this.title});

  static IdeInfo? fromJson(Object? value) {
    if (value is! Json || value['id'] is! String) return null;
    return IdeInfo(id: value['id']! as String, title: optString(value, 'title') ?? value['id']! as String);
  }

  final String id;
  final String title;
}

// ---------------------------------------------------------------- initialize

class InitializeResult {
  const InitializeResult({
    required this.protocolVersion,
    required this.bridgeName,
    required this.bridgeVersion,
    required this.agents,
    required this.sessions,
    required this.latestSeq,
    required this.replayCount,
    required this.replayTruncated,
    required this.pendingPermissions,
    required this.permissionTimeout,
    this.ides = const [],
    this.maxApprovalMode = ApprovalModeInfo.ask,
    this.features = BridgeFeatures.defaults,
    this.atPc = false,
  });

  factory InitializeResult.fromJson(Json json) {
    final agentInfo = optJson(json, 'agentInfo') ?? const {};
    final replay = optJson(json, 'replay') ?? const {};
    return InitializeResult(
      protocolVersion: optInt(json, 'protocolVersion') ?? 1,
      bridgeName: optString(agentInfo, 'name') ?? 'kumanda-bridge',
      bridgeVersion: optString(agentInfo, 'version') ?? '',
      agents: [for (final agent in optList(json, 'agents')) ?AgentInfo.fromJson(agent)],
      ides: [for (final ide in optList(json, 'ides')) ?IdeInfo.fromJson(ide)],
      maxApprovalMode: optString(json, 'maxApprovalMode') ?? ApprovalModeInfo.ask,
      sessions: [
        for (final session in optList(json, 'sessions')) SessionInfo.fromJson(asJson(session, 'session')),
      ],
      latestSeq: optInt(json, 'latestSeq') ?? 0,
      replayCount: optInt(replay, 'count') ?? 0,
      replayTruncated: optBool(replay, 'truncated') ?? false,
      pendingPermissions: optInt(json, 'pendingPermissions') ?? 0,
      permissionTimeout: Duration(
        milliseconds: ((optNum(json, 'permissionTimeoutSeconds') ?? 600) * 1000).round(),
      ),
      features: BridgeFeatures.fromJson(optJson(json, 'features')),
      atPc: optBool(optJson(json, 'presence') ?? const {}, 'atPc') ?? false,
    );
  }

  final int protocolVersion;
  final String bridgeName;
  final String bridgeVersion;
  final List<AgentInfo> agents;
  final List<IdeInfo> ides;
  final String maxApprovalMode;
  final List<SessionInfo> sessions;
  final int latestSeq;

  /// How many `session/update` frames follow this result as replay.
  final int replayCount;
  final bool replayTruncated;

  /// How many `session/request_permission` frames follow the replay as re-sends.
  final int pendingPermissions;
  final Duration permissionTimeout;
  final BridgeFeatures features;

  /// Whether a local desktop island client reported active presence at the PC.
  final bool atPc;
}

// ---------------------------------------------------------------- tool calls

/// ACP ToolKind.
enum ToolKind {
  read,
  edit,
  search,
  execute,
  fetch,
  think,
  switchMode,
  other;

  static ToolKind parse(Object? value) => switch (value) {
    'read' => read,
    'edit' => edit,
    'search' => search,
    'execute' => execute,
    'fetch' => fetch,
    'think' => think,
    'switch_mode' => switchMode,
    _ => other,
  };
}

/// ACP ToolCallStatus.
enum ToolCallStatus {
  pending,
  inProgress,
  completed,
  failed;

  static ToolCallStatus parse(Object? value) => switch (value) {
    'in_progress' => inProgress,
    'completed' => completed,
    'failed' => failed,
    _ => pending,
  };
}

/// One file's change as ACP sends it with an edit: the old and new text.
class FileDiff {
  const FileDiff({required this.path, required this.newText, this.oldText});

  final String path;

  /// Null for a new file.
  final String? oldText;
  final String newText;
}

/// An ACP ToolCall: the `tool_call` update, and `toolCall` of an approval request.
class ToolCall {
  const ToolCall({
    required this.toolCallId,
    required this.title,
    required this.kind,
    required this.status,
    this.rawInput = const {},
    this.locations = const [],
    this.toolName,
    this.parentToolCallId,
    this.diffs = const [],
  });

  factory ToolCall.fromJson(Json json) => ToolCall(
    toolCallId: reqString(json, 'toolCallId'),
    title: optString(json, 'title') ?? optString(json, 'toolName') ?? '',
    kind: ToolKind.parse(json['kind']),
    status: ToolCallStatus.parse(json['status']),
    rawInput: optJson(json, 'rawInput') ?? const {},
    locations: [
      for (final location in optList(json, 'locations'))
        if (location is Json && location['path'] is String) location['path']! as String,
    ],
    toolName: optString(json, 'toolName'),
    parentToolCallId: optString(json, 'parentToolCallId'),
    diffs: [
      for (final item in optList(json, 'content'))
        if (item is Json && item['type'] == 'diff' && item['path'] is String)
          FileDiff(
            path: item['path']! as String,
            oldText: optString(item, 'oldText'),
            newText: optString(item, 'newText') ?? '',
          ),
    ],
  );

  final String toolCallId;
  final String title;
  final ToolKind kind;
  final ToolCallStatus status;
  final Json rawInput;
  final List<String> locations;
  final String? toolName;
  final String? parentToolCallId;

  /// ACP `diff` content: what an edit changes (agy, Gemini CLI).
  final List<FileDiff> diffs;

  /// The tool's name when known (`Write`), otherwise its title.
  String get name => toolName ?? title;

  bool get changesFiles => kind == ToolKind.edit;
}

// ------------------------------------------------------------ session/update

/// The params of one `session/update` notification.
class SessionNotification {
  const SessionNotification({
    required this.sessionId,
    required this.seq,
    required this.ts,
    required this.update,
  });

  factory SessionNotification.fromJson(Json json) => SessionNotification(
    sessionId: reqString(json, 'sessionId'),
    seq: reqInt(json, 'seq'),
    ts: optTime(json, 'ts') ?? DateTime.fromMillisecondsSinceEpoch(0, isUtc: true),
    update: SessionUpdate.fromJson(asJson(json['update'], 'update')),
  );

  final String sessionId;
  final int seq;
  final DateTime ts;
  final SessionUpdate update;
}

/// `params.update` of a `session/update`, one subclass per `sessionUpdate` value.
sealed class SessionUpdate {
  const SessionUpdate();

  factory SessionUpdate.fromJson(Json json) {
    final kind = reqString(json, 'sessionUpdate');
    return switch (kind) {
      'user_message_chunk' => UserMessageChunk(_contentText(json)),
      'agent_message_chunk' => AgentMessageChunk(_contentText(json)),
      'agent_thought_chunk' => AgentThoughtChunk(_contentText(json)),
      'tool_call' => ToolCallStarted(ToolCall.fromJson(json)),
      'tool_call_update' => ToolCallProgress.fromJson(json),
      'session_state' => SessionStateChanged.fromJson(json),
      'turn_end' => TurnEnded.fromJson(json),
      'permission_requested' => PermissionRequested.fromJson(json),
      'permission_resolved' => PermissionResolved.fromJson(json),
      'agent_error' => AgentError(optString(json, 'message') ?? ''),
      'approval_mode' => ApprovalModeChanged(
        ApprovalModeInfo.fromJson(json),
        reason: optString(json, 'reason'),
      ),
      'verification' => VerificationUpdate.fromJson(json),
      _ => UnknownUpdate(kind, json),
    };
  }
}

/// Text of an ACP ContentBlock; other block types become a short placeholder.
String _contentText(Json json) {
  final content = optJson(json, 'content');
  if (content == null) return '';
  final type = optString(content, 'type');
  return type == 'text' ? optString(content, 'text') ?? '' : '[${type ?? 'content'}]';
}

final class UserMessageChunk extends SessionUpdate {
  const UserMessageChunk(this.text);
  final String text;
}

final class AgentMessageChunk extends SessionUpdate {
  const AgentMessageChunk(this.text);
  final String text;
}

final class AgentThoughtChunk extends SessionUpdate {
  const AgentThoughtChunk(this.text);
  final String text;
}

final class ToolCallStarted extends SessionUpdate {
  const ToolCallStarted(this.toolCall);
  final ToolCall toolCall;
}

/// ACP `tool_call_update`: new status and output of an earlier tool call.
final class ToolCallProgress extends SessionUpdate {
  const ToolCallProgress({
    required this.toolCallId,
    this.status,
    this.output,
    this.title,
    this.rawInput,
    this.parentToolCallId,
  });

  factory ToolCallProgress.fromJson(Json json) {
    // ACP ToolCallContent: [{"type": "content", "content": {"type": "text", "text": "..."}}]
    final texts = <String>[];
    for (final item in optList(json, 'content')) {
      final block = item is Json ? optJson(item, 'content') : null;
      final text = block == null ? null : optString(block, 'text');
      if (text != null) texts.add(text);
    }
    return ToolCallProgress(
      toolCallId: reqString(json, 'toolCallId'),
      status: json.containsKey('status') ? ToolCallStatus.parse(json['status']) : null,
      output: texts.isEmpty ? null : texts.join('\n'),
      title: optString(json, 'title'),
      rawInput: optJson(json, 'rawInput'),
      parentToolCallId: optString(json, 'parentToolCallId'),
    );
  }

  final String toolCallId;
  final ToolCallStatus? status;
  final String? output;
  final String? title;
  final Json? rawInput;
  final String? parentToolCallId;
}

final class SessionStateChanged extends SessionUpdate {
  const SessionStateChanged({
    required this.state,
    this.reason,
    this.message,
    this.agent,
    this.cwd,
    this.backend,
    this.model,
    this.effort,
    this.verification,
    this.resumedFrom,
  });

  factory SessionStateChanged.fromJson(Json json) => SessionStateChanged(
    state: SessionState.parse(json['state']),
    reason: optString(json, 'reason'),
    message: optString(json, 'message'),
    agent: optString(json, 'agent'),
    cwd: optString(json, 'cwd'),
    backend: optString(json, 'backend'),
    model: optString(json, 'model'),
    effort: optString(json, 'effort'),
    verification: optJson(json, 'verification') == null
        ? null
        : VerificationInfo.fromJson(optJson(json, 'verification')),
    resumedFrom: optString(json, 'resumedFrom'),
  );

  final SessionState state;

  /// The PC conversation this session continues a copy of.
  final String? resumedFrom;

  /// Null when the event does not say.
  final VerificationInfo? verification;

  /// Why a session closed: client, agent_exited, bridge_shutdown, bridge_restart, start_failed.
  final String? reason;
  final String? message;
  final String? agent;
  final String? cwd;

  /// Sent with the first `idle` of a session: what it runs.
  final String? backend;
  final String? model;
  final String? effort;
}

/// `turn_end.status` and the `status` of a `session/prompt` result.
enum TurnStatus {
  completed,
  cancelledByUser,
  error,
  unknown;

  static TurnStatus parse(Object? value) => switch (value) {
    'completed' => completed,
    'cancelled_by_user' => cancelledByUser,
    'error' => error,
    _ => unknown,
  };
}

final class TurnEnded extends SessionUpdate {
  const TurnEnded({
    required this.status,
    required this.isError,
    this.stopReason,
    this.subtype,
    this.terminalReason,
    this.durationMs,
    this.numTurns,
    this.costUsd,
    this.errorMessage,
  });

  factory TurnEnded.fromJson(Json json) {
    final status = TurnStatus.parse(json['status']);
    return TurnEnded(
      status: status,
      isError: optBool(json, 'isError') ?? status == TurnStatus.error,
      stopReason: optString(json, 'stopReason'),
      subtype: optString(json, 'subtype'),
      terminalReason: optString(json, 'terminalReason'),
      durationMs: optInt(json, 'durationMs'),
      numTurns: optInt(json, 'numTurns'),
      costUsd: optNum(json, 'costUsd')?.toDouble(),
      errorMessage: optString(json, 'errorMessage'),
    );
  }

  final TurnStatus status;
  final bool isError;

  /// ACP StopReason: end_turn, max_tokens, max_turn_requests, refusal, cancelled.
  final String? stopReason;
  final String? subtype;
  final String? terminalReason;
  final int? durationMs;
  final int? numTurns;
  final double? costUsd;
  final String? errorMessage;
}

final class PermissionRequested extends SessionUpdate {
  const PermissionRequested({required this.permissionId, required this.toolCall, this.expiresAt});

  factory PermissionRequested.fromJson(Json json) => PermissionRequested(
    permissionId: reqString(json, 'permissionId'),
    toolCall: ToolCall.fromJson(asJson(json['toolCall'], 'toolCall')),
    expiresAt: optTime(json, 'expiresAt'),
  );

  final String permissionId;
  final ToolCall toolCall;
  final DateTime? expiresAt;
}

final class PermissionResolved extends SessionUpdate {
  const PermissionResolved({
    required this.permissionId,
    required this.optionId,
    required this.decidedBy,
    this.toolCallId,
    this.note,
    this.reason,
  });

  factory PermissionResolved.fromJson(Json json) => PermissionResolved(
    permissionId: reqString(json, 'permissionId'),
    optionId: optString(json, 'optionId') ?? '',
    decidedBy: optString(json, 'decidedBy') ?? '',
    toolCallId: optString(json, 'toolCallId'),
    note: optString(json, 'note'),
    reason: optString(json, 'reason'),
  );

  final String permissionId;

  /// allow, deny or deny_and_stop.
  final String optionId;

  /// client, timeout, cancel, session_closed, bridge_restart, aborted.
  final String decidedBy;
  final String? toolCallId;
  final String? note;

  /// Why the bridge decided by itself (with an `auto:` decision).
  final String? reason;

  /// Decided by the bridge's rules under an approval mode, not by a person.
  bool get isAuto => decidedBy.startsWith('auto:');

  PermissionDecision? get decision => PermissionDecision.fromOptionId(optionId);
}

/// The session's approval mode changed (by a client, at turn end, or when its time ran out).
final class ApprovalModeChanged extends SessionUpdate {
  const ApprovalModeChanged(this.mode, {this.reason});

  final ApprovalModeInfo mode;

  /// `client`, `turn_end` or `expired`.
  final String? reason;
}

/// State of a PC-defined verification check (`verification` update and `verification/run`).
enum VerificationState {
  running,
  passed,
  failed,
  timeout,
  cancelled,
  error,
  unknown;

  static VerificationState parse(Object? value) => switch (value) {
    'running' => running,
    'passed' => passed,
    'failed' => failed,
    'timeout' => timeout,
    'cancelled' => cancelled,
    'error' => error,
    _ => unknown,
  };
}

/// Outcome or progress of the bridge's own verification command ("Kanıtlı Bitti").
final class VerificationUpdate extends SessionUpdate {
  const VerificationUpdate({
    required this.state,
    this.command = '',
    this.exitCode,
    this.durationMs,
    this.tail = '',
  });

  factory VerificationUpdate.fromJson(Json json) => VerificationUpdate(
    state: VerificationState.parse(json['state']),
    command: optString(json, 'command') ?? '',
    exitCode: optInt(json, 'exitCode'),
    durationMs: optInt(json, 'durationMs'),
    tail: optString(json, 'tail') ?? '',
  );

  final VerificationState state;
  final String command;
  final int? exitCode;
  final int? durationMs;
  final String tail;
}

final class AgentError extends SessionUpdate {
  const AgentError(this.message);
  final String message;
}

/// A `sessionUpdate` this app version does not know; kept so nothing is lost.
final class UnknownUpdate extends SessionUpdate {
  const UnknownUpdate(this.kind, this.json);
  final String kind;
  final Json json;
}

// ------------------------------------------------------------------- approvals

/// The three answers the bridge offers (`options[].optionId`).
enum PermissionDecision {
  allow('allow'),
  deny('deny'),
  denyAndStop('deny_and_stop');

  const PermissionDecision(this.optionId);

  final String optionId;

  static PermissionDecision? fromOptionId(String optionId) {
    for (final decision in values) {
      if (decision.optionId == optionId) return decision;
    }
    return null;
  }
}

/// The result of our answer to `session/request_permission` (SCHEMA.md §3).
///
/// The note reaches Claude only with [PermissionDecision.deny]; the bridge
/// records it in `permission_resolved` either way.
Json permissionAnswer(PermissionDecision decision, {String? note}) {
  final trimmed = note?.trim();
  return {
    'outcome': {'outcome': 'selected', 'optionId': decision.optionId},
    if (trimmed != null && trimmed.isNotEmpty) 'message': trimmed,
  };
}

class PermissionOption {
  const PermissionOption({required this.optionId, required this.name, required this.kind});

  factory PermissionOption.fromJson(Json json) => PermissionOption(
    optionId: reqString(json, 'optionId'),
    name: optString(json, 'name') ?? '',
    kind: optString(json, 'kind') ?? '',
  );

  final String optionId;
  final String name;
  final String kind;
}

/// A `session/request_permission` request from the bridge.
class PermissionRequest {
  const PermissionRequest({
    required this.rpcId,
    required this.sessionId,
    required this.permissionId,
    required this.toolCall,
    this.options = const [],
    this.expiresAt,
    this.displayName,
    this.description,
    this.blockedPath,
    this.decisionReason,
    this.agentId,
    this.autoBlockedReason,
  });

  factory PermissionRequest.fromRpc(Object rpcId, Json params) => PermissionRequest(
    rpcId: rpcId,
    sessionId: reqString(params, 'sessionId'),
    permissionId: optString(params, 'permissionId') ?? '$rpcId',
    toolCall: ToolCall.fromJson(asJson(params['toolCall'], 'toolCall')),
    options: [
      for (final option in optList(params, 'options'))
        if (option is Json && option['optionId'] is String) PermissionOption.fromJson(option),
    ],
    expiresAt: optTime(params, 'expiresAt'),
    displayName: optString(params, 'displayName'),
    description: optString(params, 'description'),
    blockedPath: optString(params, 'blockedPath'),
    decisionReason: optString(params, 'decisionReason'),
    agentId: optString(params, 'agentId'),
    autoBlockedReason: switch (optJson(params, 'autoApproval')) {
      final auto? => optString(auto, 'reason') ?? optString(auto, 'rule'),
      null => null,
    },
  );

  /// The JSON-RPC id to answer with (the same string as [permissionId]).
  final Object rpcId;
  final String sessionId;
  final String permissionId;
  final ToolCall toolCall;
  final List<PermissionOption> options;
  final DateTime? expiresAt;
  final String? displayName;
  final String? description;
  final String? blockedPath;
  final String? decisionReason;
  final String? agentId;

  /// Why an approval mode that was on did not approve this by itself.
  final String? autoBlockedReason;

  /// What to call the tool in the UI: `Write`, `Bash`, ...
  String get toolLabel => displayName ?? toolCall.name;
}

// ---------------------------------------------------------- method results

class NewSessionResult {
  const NewSessionResult({required this.sessionId, required this.cwd, this.backend, this.model, this.effort});

  factory NewSessionResult.fromJson(Json json) => NewSessionResult(
    sessionId: reqString(json, 'sessionId'),
    cwd: optString(json, 'cwd') ?? '',
    backend: optString(json, 'backend'),
    model: optString(json, 'model'),
    effort: optString(json, 'effort'),
  );

  final String sessionId;
  final String cwd;
  final String? backend;
  final String? model;
  final String? effort;
}

/// `agents/list` result.
class AgentsListing {
  const AgentsListing({required this.agents, required this.ides});

  factory AgentsListing.fromJson(Json json) => AgentsListing(
    agents: [for (final agent in optList(json, 'agents')) ?AgentInfo.fromJson(agent)],
    ides: [for (final ide in optList(json, 'ides')) ?IdeInfo.fromJson(ide)],
  );

  final List<AgentInfo> agents;
  final List<IdeInfo> ides;
}

class PromptResult {
  const PromptResult({required this.status, this.stopReason});

  factory PromptResult.fromJson(Json json) =>
      PromptResult(status: TurnStatus.parse(json['status']), stopReason: optString(json, 'stopReason'));

  final TurnStatus status;
  final String? stopReason;
}

class FolderEntry {
  const FolderEntry({required this.name, required this.path});

  factory FolderEntry.fromJson(Json json) =>
      FolderEntry(name: optString(json, 'name') ?? '', path: reqString(json, 'path'));

  final String name;
  final String path;
}

/// `folders/list` result: the allowed roots ([path] null) or one folder's subfolders.
class FolderListing {
  const FolderListing({required this.folders, this.path, this.parent, this.truncated = false});

  factory FolderListing.fromJson(Json json) => FolderListing(
    path: optString(json, 'path'),
    parent: optString(json, 'parent'),
    folders: [for (final folder in optList(json, 'folders')) FolderEntry.fromJson(asJson(folder, 'folder'))],
    truncated: optBool(json, 'truncated') ?? false,
  );

  final String? path;
  final String? parent;
  final List<FolderEntry> folders;
  final bool truncated;

  bool get isRootList => path == null;
}

/// `session/history` result.
class SessionHistoryPage {
  const SessionHistoryPage({required this.events, required this.hasMore});

  factory SessionHistoryPage.fromJson(Json json) => SessionHistoryPage(
    events: [
      for (final event in optList(json, 'events')) SessionNotification.fromJson(asJson(event, 'event')),
    ],
    hasMore: optBool(json, 'hasMore') ?? false,
  );

  final List<SessionNotification> events;
  final bool hasMore;
}

extension _IfEmpty<T> on List<T> {
  List<T> ifEmpty(List<T> fallback) => isEmpty ? fallback : this;
}
