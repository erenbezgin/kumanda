/// The app's copy of the bridge state, fed by [BridgeClient] events.
///
/// Holds the session list, each opened session's timeline and the approvals
/// waiting for an answer, and keeps the client connected to the saved pairing.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../protocol/bridge_client.dart';
import '../protocol/conversation_models.dart';
import '../protocol/file_models.dart';
import '../protocol/git_models.dart';
import '../protocol/models.dart';
import '../protocol/pairing.dart';
import 'providers.dart';
import 'timeline.dart';

/// Sessions, timelines and pending approvals. Reading it starts the connection.
final bridgeStoreProvider = NotifierProvider<BridgeStore, BridgeState>(BridgeStore.new);

/// Whether two bridge paths name the same folder (Windows: case and slashes do not matter).
bool sameFolder(String a, String b) {
  String norm(String path) => path.replaceAll('/', r'\').replaceAll(RegExp(r'\\+$'), '').toLowerCase();
  return a.isNotEmpty && norm(a) == norm(b);
}

/// An approval request still waiting for its `permission_resolved`.
class PendingApproval {
  const PendingApproval(this.request, {this.sent});

  final PermissionRequest request;

  /// Our answer, sent but not confirmed by the bridge yet.
  final PermissionDecision? sent;
}

class BridgeState {
  const BridgeState({
    this.sessions = const {},
    this.timelines = const {},
    this.approvals = const {},
    this.agents = const [],
    this.ides = const [],
    this.permissionTimeout = const Duration(minutes: 10),
    this.bridgeVersion = '',
    this.features = BridgeFeatures.defaults,
    this.atPc = false,
  });

  final Map<String, SessionInfo> sessions;
  final Map<String, SessionTimeline> timelines;

  /// By permission id, oldest first.
  final Map<String, PendingApproval> approvals;
  final List<AgentInfo> agents;

  /// IDEs the bridge found on the PC.
  final List<IdeInfo> ides;
  final Duration permissionTimeout;
  final String bridgeVersion;
  final BridgeFeatures features;

  /// Whether a local desktop island client reported active presence at the PC.
  final bool atPc;

  /// Newest first.
  List<SessionInfo> get sessionList {
    final epoch = DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);
    return sessions.values.toList()
      ..sort((a, b) => (b.createdAt ?? epoch).compareTo(a.createdAt ?? epoch));
  }

  SessionTimeline timeline(String sessionId) => timelines[sessionId] ?? SessionTimeline.empty;

  AgentInfo? agent(String id) {
    for (final agent in agents) {
      if (agent.id == id) return agent;
    }
    return null;
  }

  IdeInfo? ide(String? id) {
    for (final ide in ides) {
      if (ide.id == id) return ide;
    }
    return null;
  }

  /// Other open sessions working in [cwd] (agents there may change the same files).
  List<SessionInfo> openSessionsIn(String cwd, {String? except}) => [
    for (final session in sessions.values)
      if (session.isOpen && session.sessionId != except && sameFolder(session.cwd, cwd)) session,
  ];

  List<PendingApproval> approvalsFor(String sessionId) =>
      [for (final approval in approvals.values) if (approval.request.sessionId == sessionId) approval];

  BridgeState copyWith({
    Map<String, SessionInfo>? sessions,
    Map<String, SessionTimeline>? timelines,
    Map<String, PendingApproval>? approvals,
    List<AgentInfo>? agents,
    List<IdeInfo>? ides,
    Duration? permissionTimeout,
    String? bridgeVersion,
    BridgeFeatures? features,
    bool? atPc,
  }) => BridgeState(
    sessions: sessions ?? this.sessions,
    timelines: timelines ?? this.timelines,
    approvals: approvals ?? this.approvals,
    agents: agents ?? this.agents,
    ides: ides ?? this.ides,
    permissionTimeout: permissionTimeout ?? this.permissionTimeout,
    bridgeVersion: bridgeVersion ?? this.bridgeVersion,
    features: features ?? this.features,
    atPc: atPc ?? this.atPc,
  );
}

class BridgeStore extends Notifier<BridgeState> {
  late BridgeClient _client;
  final Set<String> _historyLoads = {};

  @override
  BridgeState build() {
    _client = ref.watch(bridgeClientProvider);
    final subscription = _client.events.listen(_onEvent);
    ref.onDispose(subscription.cancel);
    // Follow the saved pairing: connect when there is one, disconnect when it is removed.
    ref.listen<AsyncValue<Pairing?>>(pairingProvider, (previous, next) {
      if (!next.hasValue) return;
      final pairing = next.value;
      // Another bridge, or none: forget what the old one said. (Not on the
      // immediate first call, which runs inside build.)
      if (previous != null && pairing != previous.value) state = const BridgeState();
      if (pairing == null) {
        unawaited(_client.disconnect());
      } else {
        _client.connect(pairing);
      }
    }, fireImmediately: true);
    return const BridgeState();
  }

  // -------------------------------------------------------------- events

  void _onEvent(BridgeEvent event) {
    switch (event) {
      case BridgeConnected(:final result):
        _onConnected(result);
      case SessionUpdateReceived(:final notification):
        _onUpdate(notification);
      case PermissionRequestReceived(:final request, :final resent):
        final known = state.approvals[request.permissionId];
        // A re-sent request is still pending, so an answer we sent before the drop was lost.
        if (known == null || resent) {
          state = state.copyWith(approvals: {...state.approvals, request.permissionId: PendingApproval(request)});
        }
      case PendingPermissionsSynced(:final pendingIds):
        state = state.copyWith(
          approvals: {
            for (final entry in state.approvals.entries)
              if (pendingIds.contains(entry.key)) entry.key: entry.value,
          },
        );
      case BridgeHistoryReset():
        state = state.copyWith(timelines: {}, approvals: {});
      case FeaturesChanged(:final features):
        state = state.copyWith(features: features);
      case PresenceChanged(:final atPc):
        state = state.copyWith(atPc: atPc);
      case TerminalOutputReceived():
      case TerminalExitedReceived():
      case TerminalLockedReceived():
        break;
    }
  }

  void _onConnected(InitializeResult result) {
    state = state.copyWith(
      sessions: {for (final session in result.sessions) session.sessionId: session},
      agents: result.agents,
      ides: result.ides,
      permissionTimeout: result.permissionTimeout,
      bridgeVersion: result.bridgeVersion,
      features: result.features,
      atPc: result.atPc,
      timelines: result.replayTruncated
          // Missed more events than the replay holds: reload what is on screen.
          ? {for (final entry in state.timelines.entries) entry.key: entry.value.withHistoryLoaded(false)}
          : null,
    );
    if (result.replayTruncated) {
      for (final sessionId in state.timelines.keys) {
        unawaited(loadHistory(sessionId).catchError((Object _) {}));
      }
    }
  }

  void _onUpdate(SessionNotification event) {
    final update = event.update;
    var sessions = state.sessions;
    var approvals = state.approvals;
    if (update is SessionStateChanged) {
      final known = sessions[event.sessionId];
      final closed = update.state == SessionState.closed;
      final info = known == null
          ? SessionInfo(
              sessionId: event.sessionId,
              agent: update.agent ?? 'claude',
              cwd: update.cwd ?? '',
              state: update.state,
              createdAt: event.ts,
              closedAt: closed ? event.ts : null,
              closeReason: update.reason,
              backend: update.backend,
              model: update.model,
              effort: update.effort,
              verification: update.verification ?? VerificationInfo.none,
            )
          : known.copyWith(
              state: update.state,
              agent: update.agent,
              cwd: update.cwd,
              backend: update.backend,
              model: update.model,
              effort: update.effort,
              verification: update.verification,
              closedAt: closed ? event.ts : null,
              closeReason: closed ? update.reason : null,
            );
      sessions = {...sessions, event.sessionId: info};
    } else if (update is UserMessageChunk && sessions[event.sessionId]?.title == null) {
      final info = sessions[event.sessionId];
      if (info != null) {
        final title = update.text.replaceAll(RegExp(r'\s+'), ' ').trim();
        sessions = {...sessions, event.sessionId: info.copyWith(title: title)};
      }
    } else if (update is TurnEnded && sessions[event.sessionId] != null) {
      final info = sessions[event.sessionId]!;
      final turn = LastTurn(
        status: update.status,
        endedAt: event.ts,
        durationMs: update.durationMs,
        changedFiles: state.timeline(event.sessionId).filesChangedInLastTurn,
      );
      sessions = {...sessions, event.sessionId: info.copyWith(lastTurn: turn)};
    } else if (update is VerificationUpdate && sessions[event.sessionId]?.lastTurn != null) {
      final info = sessions[event.sessionId]!;
      final turn = info.lastTurn!.withVerification(update.state);
      sessions = {...sessions, event.sessionId: info.copyWith(lastTurn: turn)};
    } else if (update is ApprovalModeChanged && sessions[event.sessionId] != null) {
      sessions = {...sessions, event.sessionId: sessions[event.sessionId]!.copyWith(approvalMode: update.mode)};
    } else if (update is PermissionResolved && approvals.containsKey(update.permissionId)) {
      approvals = {...approvals}..remove(update.permissionId);
    }
    state = state.copyWith(
      sessions: sessions,
      approvals: approvals,
      timelines: {...state.timelines, event.sessionId: state.timeline(event.sessionId).add(event)},
    );
  }

  // ------------------------------------------------------------- actions

  /// Loads a session's stored events (the newest page, or the page before the oldest loaded event).
  Future<void> loadHistory(String sessionId, {bool older = false}) async {
    if (!_historyLoads.add(sessionId)) return;
    try {
      final page = await _client.sessionHistory(
        sessionId,
        beforeSeq: older ? state.timeline(sessionId).firstSeq : null,
      );
      final current = state.timeline(sessionId);
      state = state.copyWith(
        timelines: {
          ...state.timelines,
          sessionId: current.merge(page.events, historyLoaded: true, hasOlder: page.hasMore),
        },
      );
    } finally {
      _historyLoads.remove(sessionId);
    }
  }

  bool isLoadingHistory(String sessionId) => _historyLoads.contains(sessionId);

  Future<void> refreshSessions() async {
    final sessions = await _client.listSessions();
    state = state.copyWith(sessions: {for (final session in sessions) session.sessionId: session});
  }

  Future<FolderListing> listFolders([String? path]) => _client.listFolders(path);

  Future<String> newSession({
    required String cwd,
    required String agent,
    String? backend,
    String? model,
    String? effort,
    String? resume,
  }) async {
    final created = await _client.newSession(
      cwd: cwd,
      agent: agent,
      backend: backend,
      model: model,
      effort: effort,
      resume: resume,
    );
    if (!state.sessions.containsKey(created.sessionId)) {
      final info = SessionInfo(
        sessionId: created.sessionId,
        agent: agent,
        cwd: created.cwd,
        state: SessionState.idle,
        createdAt: DateTime.now().toUtc(),
        backend: created.backend ?? backend,
        model: created.model ?? model,
        effort: created.effort ?? effort,
      );
      state = state.copyWith(sessions: {...state.sessions, created.sessionId: info});
    }
    return created.sessionId;
  }

  Future<List<PcConversation>> listConversations() => _client.listConversations();

  Future<ConversationPage> readConversation(String id, {int? before, int? after}) =>
      _client.readConversation(id, before: before, after: after);

  /// Asks the bridge again which agents can run (and, with [refresh], their models).
  Future<void> refreshAgents({bool refresh = false}) async {
    final listing = await _client.listAgents(refresh: refresh);
    state = state.copyWith(agents: listing.agents, ides: listing.ides);
  }

  Future<void> openInIde(String path, String ide) => _client.openInIde(path, ide);

  /// Changes a session's approval mode; the bridge also announces it as an event.
  Future<void> setApprovalMode(String sessionId, String mode, {String? duration}) async {
    final applied = await _client.setApprovalMode(sessionId, mode, duration: duration);
    final info = state.sessions[sessionId];
    if (info != null) {
      state = state.copyWith(sessions: {...state.sessions, sessionId: info.copyWith(approvalMode: applied)});
    }
  }

  /// Re-runs the PC-defined verification check for [sessionId].
  Future<VerificationUpdate> runVerification(String sessionId) => _client.runVerification(sessionId);

  Future<GitStatus> gitStatus(String path) => _client.gitStatus(path);

  Future<GitLogPage> gitLog(String path, {int? limit, int skip = 0}) => _client.gitLog(path, limit: limit, skip: skip);

  Future<GitDiff> gitDiff(String path, {String? commit, String? file}) =>
      _client.gitDiff(path, commit: commit, file: file);

  Future<GitCommit> gitCommit(
    String path, {
    required List<String> files,
    required String message,
    required String? head,
  }) => _client.gitCommit(path, files: files, message: message, head: head);

  Future<String> gitWorktreeAdd(String path, {String? name}) => _client.gitWorktreeAdd(path, name: name);

  Future<void> gitWorktreeRemove(String path) => _client.gitWorktreeRemove(path);

  Future<FileListing> filesList([String? path]) => _client.filesList(path);

  Future<FileStat> filesStat(String path) => _client.filesStat(path);

  Future<FileReadResult> filesRead(String path) => _client.filesRead(path);

  Future<FileSearchResult> filesSearch(
    String path,
    String query, {
    FileSearchScope scope = FileSearchScope.name,
    bool caseSensitive = false,
  }) => _client.filesSearch(path, query, scope: scope, caseSensitive: caseSensitive);

  Future<FileDownloadChunk> filesDownload(
    String path, {
    required int offset,
    int? length,
    String? version,
  }) => _client.filesDownload(path, offset: offset, length: length, version: version);

  Future<FileWriteResult> filesWrite({
    required String path,
    required String text,
    required String encoding,
    required String eol,
    required String? baseVersion,
  }) => _client.filesWrite(
    path: path,
    text: text,
    encoding: encoding,
    eol: eol,
    baseVersion: baseVersion,
  );

  Future<String> filesCreateFolder(String path) => _client.filesCreateFolder(path);

  Future<UploadBeginResult> filesUploadBegin({
    required String path,
    required int size,
    required String? baseVersion,
  }) => _client.filesUploadBegin(path: path, size: size, baseVersion: baseVersion);

  Future<UploadChunkResult> filesUploadChunk({
    required String uploadId,
    required int offset,
    required String data,
  }) => _client.filesUploadChunk(uploadId: uploadId, offset: offset, data: data);

  Future<FileWriteResult> filesUploadCommit({
    required String uploadId,
    required String sha256,
  }) => _client.filesUploadCommit(uploadId: uploadId, sha256: sha256);

  Future<void> filesUploadAbort(String uploadId) => _client.filesUploadAbort(uploadId);

  Future<FileDeleteResult> filesDelete({
    required String path,
    String? version,
    int? items,
  }) => _client.filesDelete(path: path, version: version, items: items);

  /// Sends a prompt. Completes when the turn ends; progress arrives as events.
  Future<PromptResult> prompt(String sessionId, String text) => _client.prompt(sessionId, text);

  Future<bool> cancel(String sessionId) => _client.cancel(sessionId);

  Future<void> closeSession(String sessionId) => _client.closeSession(sessionId);

  /// Answers an approval. False when there is no connection to send it on.
  bool answer(PendingApproval approval, PermissionDecision decision, {String? note}) {
    final request = approval.request;
    if (!_client.answerPermission(request, decision, note: note)) return false;
    if (state.approvals.containsKey(request.permissionId)) {
      state = state.copyWith(
        approvals: {...state.approvals, request.permissionId: PendingApproval(request, sent: decision)},
      );
    }
    return true;
  }
}
