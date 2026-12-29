/// Pure Dart connection failure model and diagnosis classifier.
///
/// Maps structured per-address failures recorded by `BridgeClient` into a
/// single [ConnectionDiagnosis] across the five-step chain:
/// phone internet -> Tailscale on phone -> computer -> bridge -> account & token.
///
/// Contains no Flutter imports and no user-facing text; Turkish copy lives in
/// `app/lib/l10n/strings.dart`.
library;

import 'dart:async';
import 'dart:io'
    show
        CertificateException,
        HandshakeException,
        HttpException,
        SocketException,
        TlsException,
        WebSocketException;

import 'jsonrpc.dart';
import 'pairing.dart';

/// Broad exception category captured for one connection attempt.
enum FailureKind {
  /// Opening the socket timed out (DNS or TCP connect).
  timeout,

  /// [SocketException]: DNS failure, connection refused, unreachable, reset, etc.
  socket,

  /// [WebSocketException] during the HTTP upgrade handshake.
  webSocket,

  /// [HttpException] during the HTTP upgrade handshake.
  http,

  /// [CertificateException] during TLS verification.
  certificate,

  /// [HandshakeException] or other [TlsException] during TLS verification.
  tlsHandshake,

  /// WebSocket opened, but `initialize` did not complete in time (or close 4408).
  handshakeTimeout,

  /// Bridge rejected the token (JSON-RPC -32000 or close 4401).
  authRejected,

  /// WebSocket closed before ready, or dropped after connecting.
  closed,

  /// Any other exception.
  other,
}

/// Structured failure captured for one address during a connect attempt.
class AddressFailure {
  const AddressFailure({
    required this.address,
    required this.kind,
    this.httpStatus,
    this.osErrorCode,
    this.closeCode,
    this.message = '',
  });

  factory AddressFailure.fromError(BridgeAddress address, Object error, {int? closeCode}) =>
      switch (error) {
        TimeoutException() => AddressFailure(
          address: address,
          kind: FailureKind.timeout,
          closeCode: closeCode,
          message: describeConnectionError(error),
        ),
        SocketException(:final osError) => AddressFailure(
          address: address,
          kind: FailureKind.socket,
          osErrorCode: osError?.errorCode,
          closeCode: closeCode,
          message: _socketDetail(error),
        ),
        // dart:io keeps the status in its own field, not in [message].
        WebSocketException(:final message, :final httpStatusCode) => AddressFailure(
          address: address,
          kind: FailureKind.webSocket,
          httpStatus: httpStatusCode ?? parseHttpStatus(message),
          closeCode: closeCode,
          message: message,
        ),
        HttpException(:final message) => AddressFailure(
          address: address,
          kind: FailureKind.http,
          httpStatus: parseHttpStatus(message),
          closeCode: closeCode,
          message: message,
        ),
        CertificateException(:final osError) => AddressFailure(
          address: address,
          kind: FailureKind.certificate,
          osErrorCode: osError?.errorCode,
          closeCode: closeCode,
          message: _tlsDetail(error),
        ),
        HandshakeException(:final osError) => AddressFailure(
          address: address,
          kind: FailureKind.tlsHandshake,
          osErrorCode: osError?.errorCode,
          closeCode: closeCode,
          message: _tlsDetail(error),
        ),
        TlsException(:final osError) => AddressFailure(
          address: address,
          kind: FailureKind.tlsHandshake,
          osErrorCode: osError?.errorCode,
          closeCode: closeCode,
          message: _tlsDetail(error),
        ),
        _ => AddressFailure(
          address: address,
          kind: FailureKind.other,
          closeCode: closeCode,
          message: describeConnectionError(error),
        ),
      };

  final BridgeAddress address;
  final FailureKind kind;
  final int? httpStatus;
  final int? osErrorCode;
  final int? closeCode;
  final String message;

  bool get isLoopback {
    final host = address.host.toLowerCase();
    return host == 'localhost' || host == '127.0.0.1' || host == '::1' || host == '[::1]' || host.startsWith('127.');
  }

  /// Plain-text technical summary for the folded detail section. Never contains a token.
  String describe() {
    final parts = <String>[
      kind.name,
      if (httpStatus != null) 'HTTP $httpStatus',
      if (osErrorCode != null) 'OS $osErrorCode',
      if (closeCode != null) 'close $closeCode',
      if (message.isNotEmpty) message,
    ];
    return '${address.label}: ${parts.join(' · ')}';
  }
}

/// Diagnosed cause. "Network blocks Tailscale" is deliberately not a value here;
/// it can only appear as a [PossibleCause] so it is never claimed as certain.
enum DiagnosisCause {
  connected,
  noNetwork,
  tailscaleOffOnPhone,
  pcUnreachable,
  bridgeNotRunning,
  accountRefused,
  tokenChanged,
  certificateUntrusted,
  handshakeTimeout,
  unknown,
}

/// Ordered links in the chain shown to the user.
enum DiagnosisStepId {
  phoneInternet,
  phoneTailscale,
  computer,
  bridge,
  accountAndToken,
}

enum StepState { ok, problem, unknown }

class DiagnosisStep {
  const DiagnosisStep(this.id, this.state);

  final DiagnosisStepId id;
  final StepState state;
}

/// Facts directly established by the observed failure(s).
enum CertainFinding {
  connected,
  networkUnavailable,
  tailscaleNameNotResolved,
  hostNameNotResolved,
  connectTimedOut,
  nameResolvedConnectFailed,
  noRouteToPc,
  tailscaleServeBadGateway,
  connectionRefused,
  tailscaleAccountRejected,
  tokenRejected,
  certificateVerificationFailed,
  handshakeTimedOut,
  connectionClosed,
  localFallbackAlsoFailed,
  noFailureRecorded,
}

/// Candidate reasons in likelihood order when evidence allows more than one.
enum PossibleCause {
  phoneNoNetwork,
  phoneTailscaleOff,
  phoneTailscaleStalled,
  networkBlocksTailscale,
  pcOffOrAsleep,
  pcTailscaleOff,
  bridgeNotRunning,
  usbReverseMissing,
  firewallOrDifferentNetwork,
  wrongAddressOrDns,
  certificateOrClock,
  captivePortalOrProxy,
  accountNotAllowed,
  tokenChanged,
  bridgeSlowOrRestarting,
  connectionDropped,
}

class ConnectionDiagnosis {
  const ConnectionDiagnosis({
    required this.cause,
    required this.steps,
    required this.certainFindings,
    required this.possibleCauses,
    required this.failures,
    this.primaryFailure,
    this.ambiguous = false,
  });

  final DiagnosisCause cause;

  /// Always the five steps in order:
  /// phoneInternet -> phoneTailscale -> computer -> bridge -> accountAndToken.
  final List<DiagnosisStep> steps;
  final List<CertainFinding> certainFindings;
  final List<PossibleCause> possibleCauses;
  final List<AddressFailure> failures;
  final AddressFailure? primaryFailure;

  /// True when the evidence admits more than one plausible explanation.
  final bool ambiguous;

  /// The first step with [StepState.problem], or null when connected / unknown.
  DiagnosisStepId? get firstBrokenStep {
    for (final step in steps) {
      if (step.state == StepState.problem) return step.id;
    }
    return null;
  }

  /// Technical summary lines, one per address failure. Never contains a token.
  List<String> get technicalDetails => [for (final failure in failures) failure.describe()];
}

/// Concise error text kept on `BridgeStatus.error` for existing displays/tests.
String describeConnectionError(Object error) => switch (error) {
  TimeoutException() => 'timed out',
  SocketException(:final osError, :final message) =>
    osError != null && osError.message.isNotEmpty ? osError.message : message,
  WebSocketException(:final message) => message,
  HttpException(:final message) => message,
  TlsException() => _tlsDetail(error),
  _ => '$error',
};

final _httpStatusPattern = RegExp(
  r'(?:status\s+code\s*[:=]?\s*|HTTP(?:/\d(?:\.\d)?)?\s+)([1-5]\d{2})\b',
  caseSensitive: false,
);

/// Extracts an HTTP status code from a WebSocket/HTTP exception message, if present.
int? parseHttpStatus(String message) {
  final match = _httpStatusPattern.firstMatch(message);
  return match == null ? null : int.tryParse(match.group(1)!);
}

/// Classifies per-address failures (or a connected/authFailed state) into a diagnosis.
ConnectionDiagnosis classifyFailures(
  List<AddressFailure> failures, {
  bool isConnected = false,
  BridgeAddress? connectedAddress,
  bool authFailed = false,
}) {
  if (isConnected) {
    final viaTailscale = connectedAddress?.isTailscale ?? false;
    return ConnectionDiagnosis(
      cause: DiagnosisCause.connected,
      steps: viaTailscale
          ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.ok, StepState.ok)
          : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.ok, StepState.ok),
      certainFindings: const [CertainFinding.connected],
      possibleCauses: const [],
      failures: const [],
    );
  }

  final snapshot = List<AddressFailure>.unmodifiable(failures);

  if (snapshot.isEmpty) {
    return authFailed
        ? _tokenChanged(null, snapshot)
        : ConnectionDiagnosis(
            cause: DiagnosisCause.unknown,
            steps: _steps(StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown),
            certainFindings: const [CertainFinding.noFailureRecorded],
            possibleCauses: const [PossibleCause.bridgeSlowOrRestarting, PossibleCause.connectionDropped],
            failures: snapshot,
            ambiguous: true,
          );
  }

  if (authFailed) {
    final authFailure = snapshot.firstWhere(
      (f) => f.kind == FailureKind.authRejected || f.closeCode == BridgeCloseCode.unauthorized,
      orElse: () => snapshot.first,
    );
    return _tokenChanged(authFailure, snapshot);
  }

  final primary = _pickPrimary(snapshot);
  return _diagnosePrimary(primary, snapshot);
}

/// Chooses the most informative failure when multiple addresses were tried.
///
/// Prevents a missing USB fallback (`127.0.0.1` refused) from hiding the real
/// Tailscale failure (DNS off, PC unreachable, 502, 403, untrusted cert).
AddressFailure _pickPrimary(List<AddressFailure> failures) {
  final classified = [for (final f in failures) (f, _classifySingle(f))];

  for (final (failure, cause) in classified) {
    if (cause == DiagnosisCause.tokenChanged || cause == DiagnosisCause.accountRefused) {
      return failure;
    }
  }

  final tailscale = [
    for (final entry in classified)
      if (entry.$1.address.isTailscale) entry,
  ];
  if (tailscale.isNotEmpty) {
    for (final (failure, cause) in tailscale) {
      if (cause != DiagnosisCause.unknown) return failure;
    }
    for (final (failure, cause) in classified) {
      if (!failure.address.isTailscale && !failure.isLoopback && cause != DiagnosisCause.unknown) {
        return failure;
      }
    }
    return tailscale.first.$1;
  }

  for (final (failure, cause) in classified) {
    if (cause != DiagnosisCause.unknown) return failure;
  }
  return failures.first;
}

DiagnosisCause _classifySingle(AddressFailure failure) {
  if (failure.kind == FailureKind.authRejected ||
      failure.closeCode == BridgeCloseCode.unauthorized ||
      failure.httpStatus == 401) {
    return DiagnosisCause.tokenChanged;
  }
  if (failure.httpStatus == 403) return DiagnosisCause.accountRefused;
  if (failure.kind == FailureKind.handshakeTimeout ||
      failure.closeCode == BridgeCloseCode.initializeTimeout) {
    return DiagnosisCause.handshakeTimeout;
  }
  if (failure.kind == FailureKind.certificate || failure.kind == FailureKind.tlsHandshake) {
    return DiagnosisCause.certificateUntrusted;
  }
  if (failure.httpStatus == 502 || failure.httpStatus == 503 || failure.httpStatus == 504) {
    return DiagnosisCause.bridgeNotRunning;
  }
  if (_isRefusedFailure(failure)) return DiagnosisCause.bridgeNotRunning;
  if (_isNoNetworkFailure(failure)) return DiagnosisCause.noNetwork;
  if (_isDnsFailure(failure)) {
    return _isTsNetHost(failure.address.host) ? DiagnosisCause.tailscaleOffOnPhone : DiagnosisCause.noNetwork;
  }
  if (_isUnreachableFailure(failure)) return DiagnosisCause.pcUnreachable;
  return DiagnosisCause.unknown;
}

ConnectionDiagnosis _diagnosePrimary(AddressFailure primary, List<AddressFailure> all) {
  final cause = _classifySingle(primary);
  final viaTailscale = primary.address.isTailscale;
  return switch (cause) {
    DiagnosisCause.connected => classifyFailures(const [], isConnected: true, connectedAddress: primary.address),
    DiagnosisCause.tokenChanged => _tokenChanged(primary, all),
    DiagnosisCause.accountRefused => ConnectionDiagnosis(
      cause: DiagnosisCause.accountRefused,
      steps: viaTailscale
          ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.ok, StepState.problem)
          : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.ok, StepState.problem),
      certainFindings: const [CertainFinding.tailscaleAccountRejected],
      possibleCauses: const [PossibleCause.accountNotAllowed],
      failures: all,
      primaryFailure: primary,
    ),
    DiagnosisCause.handshakeTimeout => ConnectionDiagnosis(
      cause: DiagnosisCause.handshakeTimeout,
      steps: viaTailscale
          ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.problem, StepState.unknown)
          : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.problem, StepState.unknown),
      certainFindings: const [CertainFinding.handshakeTimedOut],
      possibleCauses: const [PossibleCause.bridgeSlowOrRestarting, PossibleCause.connectionDropped],
      failures: all,
      primaryFailure: primary,
      ambiguous: true,
    ),
    DiagnosisCause.certificateUntrusted => ConnectionDiagnosis(
      cause: DiagnosisCause.certificateUntrusted,
      steps: viaTailscale
          ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.problem, StepState.unknown)
          : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.problem, StepState.unknown),
      certainFindings: const [CertainFinding.certificateVerificationFailed],
      possibleCauses: const [PossibleCause.certificateOrClock, PossibleCause.captivePortalOrProxy],
      failures: all,
      primaryFailure: primary,
      ambiguous: true,
    ),
    DiagnosisCause.bridgeNotRunning => _bridgeNotRunning(primary, all),
    DiagnosisCause.noNetwork => _noNetwork(primary, all),
    DiagnosisCause.tailscaleOffOnPhone => _tailscaleOff(primary, all),
    DiagnosisCause.pcUnreachable => _pcUnreachable(primary, all),
    DiagnosisCause.unknown => ConnectionDiagnosis(
      cause: DiagnosisCause.unknown,
      steps: _steps(StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown),
      certainFindings: [if (primary.kind == FailureKind.closed) CertainFinding.connectionClosed],
      possibleCauses: [
        PossibleCause.bridgeSlowOrRestarting,
        PossibleCause.connectionDropped,
        if (viaTailscale) PossibleCause.networkBlocksTailscale,
      ],
      failures: all,
      primaryFailure: primary,
      ambiguous: true,
    ),
  };
}

ConnectionDiagnosis _tokenChanged(AddressFailure? failure, List<AddressFailure> all) {
  final steps = failure == null
      ? _steps(StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown, StepState.problem)
      : failure.address.isTailscale
      ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.ok, StepState.problem)
      : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.ok, StepState.problem);
  return ConnectionDiagnosis(
    cause: DiagnosisCause.tokenChanged,
    steps: steps,
    certainFindings: const [CertainFinding.tokenRejected],
    possibleCauses: const [PossibleCause.tokenChanged],
    failures: all,
    primaryFailure: failure,
  );
}

ConnectionDiagnosis _bridgeNotRunning(AddressFailure primary, List<AddressFailure> all) {
  final status = primary.httpStatus;
  if (status == 502 || status == 503 || status == 504) {
    final isBadGateway = status == 502;
    return ConnectionDiagnosis(
      cause: DiagnosisCause.bridgeNotRunning,
      steps: primary.address.isTailscale
          ? _steps(StepState.ok, StepState.ok, StepState.ok, StepState.problem, StepState.unknown)
          : _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.problem, StepState.unknown),
      certainFindings: const [CertainFinding.tailscaleServeBadGateway],
      possibleCauses: isBadGateway
          ? const [PossibleCause.bridgeNotRunning]
          : const [PossibleCause.bridgeSlowOrRestarting, PossibleCause.bridgeNotRunning],
      failures: all,
      primaryFailure: primary,
      ambiguous: !isBadGateway,
    );
  }
  if (primary.address.isTailscale) {
    return ConnectionDiagnosis(
      cause: DiagnosisCause.bridgeNotRunning,
      steps: _steps(StepState.ok, StepState.ok, StepState.ok, StepState.problem, StepState.unknown),
      certainFindings: const [CertainFinding.connectionRefused],
      possibleCauses: const [PossibleCause.bridgeNotRunning],
      failures: all,
      primaryFailure: primary,
    );
  }
  if (primary.isLoopback) {
    return ConnectionDiagnosis(
      cause: DiagnosisCause.bridgeNotRunning,
      steps: _steps(StepState.unknown, StepState.unknown, StepState.unknown, StepState.problem, StepState.unknown),
      certainFindings: const [CertainFinding.connectionRefused],
      possibleCauses: const [PossibleCause.bridgeNotRunning, PossibleCause.usbReverseMissing],
      failures: all,
      primaryFailure: primary,
      ambiguous: true,
    );
  }
  return ConnectionDiagnosis(
    cause: DiagnosisCause.bridgeNotRunning,
    steps: _steps(StepState.unknown, StepState.unknown, StepState.ok, StepState.problem, StepState.unknown),
    certainFindings: const [CertainFinding.connectionRefused],
    possibleCauses: const [PossibleCause.bridgeNotRunning],
    failures: all,
    primaryFailure: primary,
  );
}

ConnectionDiagnosis _noNetwork(AddressFailure primary, List<AddressFailure> all) {
  if (_isNoNetworkFailure(primary)) {
    return ConnectionDiagnosis(
      cause: DiagnosisCause.noNetwork,
      steps: _steps(StepState.problem, StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown),
      certainFindings: const [CertainFinding.networkUnavailable],
      possibleCauses: const [PossibleCause.phoneNoNetwork],
      failures: all,
      primaryFailure: primary,
    );
  }
  // Non-.ts.net DNS failure: either no network or a mistyped/unresolvable host.
  return ConnectionDiagnosis(
    cause: DiagnosisCause.noNetwork,
    steps: _steps(StepState.problem, StepState.unknown, StepState.unknown, StepState.unknown, StepState.unknown),
    certainFindings: const [CertainFinding.hostNameNotResolved],
    possibleCauses: const [PossibleCause.phoneNoNetwork, PossibleCause.wrongAddressOrDns],
    failures: all,
    primaryFailure: primary,
    ambiguous: true,
  );
}

ConnectionDiagnosis _tailscaleOff(AddressFailure primary, List<AddressFailure> all) {
  final lanRefused = all.any(
    (other) => !identical(other, primary) && !other.address.isTailscale && !other.isLoopback && _isRefusedFailure(other),
  );
  return ConnectionDiagnosis(
    cause: DiagnosisCause.tailscaleOffOnPhone,
    steps: _steps(StepState.unknown, StepState.problem, StepState.unknown, StepState.unknown, StepState.unknown),
    certainFindings: [
      CertainFinding.tailscaleNameNotResolved,
      if (lanRefused) CertainFinding.localFallbackAlsoFailed,
    ],
    possibleCauses: [
      PossibleCause.phoneTailscaleOff,
      PossibleCause.phoneNoNetwork,
      PossibleCause.networkBlocksTailscale,
      if (lanRefused) PossibleCause.bridgeNotRunning,
    ],
    failures: all,
    primaryFailure: primary,
    ambiguous: true,
  );
}

ConnectionDiagnosis _pcUnreachable(AddressFailure primary, List<AddressFailure> all) {
  final noRoute = _isNoRouteFailure(primary);
  if (primary.address.isTailscale) {
    if (primary.kind == FailureKind.socket) {
      final dnsResolved = _isTsNetHost(primary.address.host);
      return ConnectionDiagnosis(
        cause: DiagnosisCause.pcUnreachable,
        steps: dnsResolved
            ? _steps(StepState.unknown, StepState.ok, StepState.problem, StepState.unknown, StepState.unknown)
            : _steps(StepState.unknown, StepState.unknown, StepState.problem, StepState.unknown, StepState.unknown),
        certainFindings: [
          if (dnsResolved) CertainFinding.nameResolvedConnectFailed,
          noRoute ? CertainFinding.noRouteToPc : CertainFinding.connectTimedOut,
        ],
        possibleCauses: const [
          PossibleCause.pcOffOrAsleep,
          PossibleCause.pcTailscaleOff,
          PossibleCause.networkBlocksTailscale,
        ],
        failures: all,
        primaryFailure: primary,
        ambiguous: true,
      );
    }
    // TimeoutException wraps both DNS lookup and TCP connect in connectIoSocket.
    return ConnectionDiagnosis(
      cause: DiagnosisCause.pcUnreachable,
      steps: _steps(StepState.unknown, StepState.unknown, StepState.problem, StepState.unknown, StepState.unknown),
      certainFindings: const [CertainFinding.connectTimedOut],
      possibleCauses: const [
        PossibleCause.pcOffOrAsleep,
        PossibleCause.pcTailscaleOff,
        PossibleCause.networkBlocksTailscale,
        PossibleCause.phoneTailscaleStalled,
      ],
      failures: all,
      primaryFailure: primary,
      ambiguous: true,
    );
  }
  return ConnectionDiagnosis(
    cause: DiagnosisCause.pcUnreachable,
    steps: _steps(StepState.unknown, StepState.unknown, StepState.problem, StepState.unknown, StepState.unknown),
    certainFindings: [noRoute ? CertainFinding.noRouteToPc : CertainFinding.connectTimedOut],
    possibleCauses: const [PossibleCause.pcOffOrAsleep, PossibleCause.firewallOrDifferentNetwork],
    failures: all,
    primaryFailure: primary,
    ambiguous: true,
  );
}

List<DiagnosisStep> _steps(
  StepState phoneInternet,
  StepState phoneTailscale,
  StepState computer,
  StepState bridge,
  StepState accountAndToken,
) => List.unmodifiable([
  DiagnosisStep(DiagnosisStepId.phoneInternet, phoneInternet),
  DiagnosisStep(DiagnosisStepId.phoneTailscale, phoneTailscale),
  DiagnosisStep(DiagnosisStepId.computer, computer),
  DiagnosisStep(DiagnosisStepId.bridge, bridge),
  DiagnosisStep(DiagnosisStepId.accountAndToken, accountAndToken),
]);

bool _isTsNetHost(String host) => host.toLowerCase().endsWith('.ts.net');

bool _isDnsFailure(AddressFailure failure) {
  if (failure.kind != FailureKind.socket) return false;
  final code = failure.osErrorCode;
  // Linux glibc EAI_NONAME/AGAIN/NODATA (-2, -3, -5) and Windows WSA DNS errors.
  if (code == -2 || code == -3 || code == -5 || code == 11001 || code == 11002 || code == 11004) {
    return true;
  }
  final m = failure.message.toLowerCase();
  return m.contains('failed host lookup') ||
      m.contains('no address associated with hostname') ||
      m.contains('name or service not known') ||
      m.contains('temporary failure in name resolution') ||
      m.contains('nodename nor servname') ||
      m.contains('no such host') ||
      m.contains('host not found');
}

bool _isNoNetworkFailure(AddressFailure failure) {
  if (failure.kind != FailureKind.socket) return false;
  final code = failure.osErrorCode;
  // Linux/Android ENETDOWN=100, ENETUNREACH=101; Windows WSAENETDOWN=10050, WSAENETUNREACH=10051.
  if (code == 100 || code == 101 || code == 10050 || code == 10051) return true;
  final m = failure.message.toLowerCase();
  return m.contains('network is unreachable') ||
      m.contains('network unreachable') ||
      m.contains('network is down');
}

bool _isRefusedFailure(AddressFailure failure) {
  if (failure.kind != FailureKind.socket) return false;
  final code = failure.osErrorCode;
  // Linux/Android ECONNREFUSED=111; Windows WSAECONNREFUSED=10061.
  if (code == 111 || code == 10061) return true;
  return failure.message.toLowerCase().contains('connection refused');
}

bool _isUnreachableFailure(AddressFailure failure) {
  if (failure.kind == FailureKind.timeout) return true;
  if (failure.kind != FailureKind.socket) return false;
  final code = failure.osErrorCode;
  // Linux/Android ETIMEDOUT=110, EHOSTDOWN=112, EHOSTUNREACH=113; Windows 10060, 10064, 10065.
  if (code == 110 || code == 112 || code == 113 || code == 10060 || code == 10064 || code == 10065) {
    return true;
  }
  final m = failure.message.toLowerCase();
  return m.contains('timed out') ||
      m.contains('no route to host') ||
      m.contains('host is unreachable') ||
      m.contains('host unreachable') ||
      m.contains('host is down');
}

bool _isNoRouteFailure(AddressFailure failure) {
  if (failure.kind != FailureKind.socket) return false;
  final code = failure.osErrorCode;
  if (code == 112 || code == 113 || code == 10064 || code == 10065) return true;
  final m = failure.message.toLowerCase();
  return m.contains('no route to host') ||
      m.contains('host is unreachable') ||
      m.contains('host unreachable') ||
      m.contains('host is down');
}

String _socketDetail(SocketException error) {
  final osMessage = error.osError?.message ?? '';
  if (osMessage.isEmpty) return error.message;
  if (error.message.isEmpty || error.message == osMessage) return osMessage;
  return '${error.message} ($osMessage)';
}

String _tlsDetail(TlsException error) {
  final osMessage = error.osError?.message ?? '';
  if (osMessage.isEmpty || osMessage == error.message) return error.message;
  return error.message.isEmpty ? osMessage : '${error.message} ($osMessage)';
}
