import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/connection_diagnosis.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/pairing.dart';
import 'package:kumanda/protocol/transport.dart';

import '../support/fake_bridge.dart';

/// Fake connector that throws a scripted exception per host or hands out a [FakeSocket].
class _FaultyBridge {
  final Map<String, Object> errors = {};
  final List<FakeSocket> sockets = [];
  bool ignoreClose = false;
  void Function(FakeSocket socket)? onOpen;

  Future<BridgeSocket> connect(Uri uri) async {
    final error = errors[uri.host];
    if (error != null) throw error;
    final socket = ignoreClose ? _StickySocket() : FakeSocket();
    sockets.add(socket);
    onOpen?.call(socket);
    return socket;
  }
}

/// Fake socket whose `close()` leaves `messages` open to simulate a stalled peer.
class _StickySocket extends FakeSocket {
  bool closeCalled = false;

  @override
  Future<void> close([int? code, String? reason]) async {
    closeCalled = true;
  }
}

ConnectionDiagnosis _byId(BridgeStatus status, Pairing pairing) => diagnoseConnection(status, pairing: pairing);

StepState _step(ConnectionDiagnosis diagnosis, DiagnosisStepId id) =>
    diagnosis.steps.singleWhere((s) => s.id == id).state;

void main() {
  late _FaultyBridge bridge;
  late BridgeClient client;

  setUp(() {
    bridge = _FaultyBridge();
    client = BridgeClient(
      connector: bridge.connect,
      backoff: const [Duration(hours: 1)],
      handshakeTimeout: const Duration(milliseconds: 40),
    );
  });

  tearDown(() => client.dispose());

  Future<ConnectionDiagnosis> connectAndDiagnose(Pairing target) async {
    client.connect(target);
    await settle();
    return _byId(client.status, target);
  }

  test('no network on the phone (ENETUNREACH) highlights phone internet step', () async {
    bridge.errors['pc.tail1234.ts.net'] = SocketException(
      'Network is unreachable',
      osError: OSError('Network is unreachable', 101),
    );
    bridge.errors['127.0.0.1'] = SocketException(
      'Connection refused',
      osError: OSError('Connection refused', 111),
    );

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.noNetwork);
    expect(diag.firstBrokenStep, DiagnosisStepId.phoneInternet);
    expect(_step(diag, DiagnosisStepId.phoneInternet), StepState.problem);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.unknown);
    expect(diag.certainFindings, [CertainFinding.networkUnavailable]);
    expect(diag.ambiguous, isFalse);
    expect(diag.failures, hasLength(2));
    expect(diag.failures.first.kind, FailureKind.socket);
    expect(diag.failures.first.osErrorCode, 101);
  });

  test('no network also recognises Windows WSAENETDOWN (10050) and non-ts.net DNS failure', () {
    final winDown = classifyFailures([
      AddressFailure.fromError(
        const BridgeAddress(host: '192.168.1.5', port: 8765),
        SocketException('Network is down', osError: OSError('Network is down', 10050)),
      ),
    ]);
    expect(winDown.cause, DiagnosisCause.noNetwork);
    expect(winDown.ambiguous, isFalse);

    final hostDns = classifyFailures([
      AddressFailure.fromError(
        const BridgeAddress(host: 'pc.local', port: 8765),
        SocketException("Failed host lookup: 'pc.local'", osError: OSError('No address associated', 7)),
      ),
    ]);
    expect(hostDns.cause, DiagnosisCause.noNetwork);
    expect(hostDns.certainFindings, [CertainFinding.hostNameNotResolved]);
    expect(hostDns.possibleCauses, [PossibleCause.phoneNoNetwork, PossibleCause.wrongAddressOrDns]);
    expect(hostDns.ambiguous, isTrue);
  });

  test('.ts.net DNS failure diagnoses Tailscale off on phone even when local fallback refuses', () async {
    bridge.errors['pc.tail1234.ts.net'] = SocketException(
      "Failed host lookup: 'pc.tail1234.ts.net'",
      osError: OSError('No address associated with hostname', 7),
    );
    bridge.errors['127.0.0.1'] = SocketException(
      'Connection refused',
      osError: OSError('Connection refused', 111),
    );

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.tailscaleOffOnPhone);
    expect(diag.firstBrokenStep, DiagnosisStepId.phoneTailscale);
    expect(_step(diag, DiagnosisStepId.phoneInternet), StepState.unknown);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.problem);
    expect(diag.certainFindings, [CertainFinding.tailscaleNameNotResolved]);
    expect(diag.possibleCauses, [
      PossibleCause.phoneTailscaleOff,
      PossibleCause.phoneNoNetwork,
      PossibleCause.networkBlocksTailscale,
    ]);
    expect(diag.ambiguous, isTrue);
    expect(diag.technicalDetails.join('\n'), isNot(contains(token)));
  });

  test('.ts.net DNS failure plus LAN refused records extra local fallback finding', () {
    const lanPairing = Pairing(
      addresses: [
        BridgeAddress(host: 'pc.tail1234.ts.net', port: 443, secure: true),
        BridgeAddress(host: '192.168.1.20', port: 8765),
      ],
      token: token,
    );
    final diag = classifyFailures([
      AddressFailure.fromError(
        lanPairing.addresses[0],
        SocketException("Failed host lookup: 'pc.tail1234.ts.net'", osError: OSError('', -2)),
      ),
      AddressFailure.fromError(
        lanPairing.addresses[1],
        SocketException('Connection refused', osError: OSError('Connection refused', 111)),
      ),
    ]);
    expect(diag.cause, DiagnosisCause.tailscaleOffOnPhone);
    expect(diag.certainFindings, contains(CertainFinding.localFallbackAlsoFailed));
    expect(diag.possibleCauses, contains(PossibleCause.bridgeNotRunning));
  });

  test('PC unreachable on no route after DNS resolves marks Tailscale ok and computer problem', () async {
    bridge.errors['pc.tail1234.ts.net'] = SocketException(
      'No route to host',
      osError: OSError('No route to host', 113),
    );
    bridge.errors['127.0.0.1'] = SocketException(
      'Connection refused',
      osError: OSError('Connection refused', 10061),
    );

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.pcUnreachable);
    expect(diag.firstBrokenStep, DiagnosisStepId.computer);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.ok);
    expect(_step(diag, DiagnosisStepId.computer), StepState.problem);
    expect(diag.certainFindings, [CertainFinding.nameResolvedConnectFailed, CertainFinding.noRouteToPc]);
    expect(diag.possibleCauses, [
      PossibleCause.pcOffOrAsleep,
      PossibleCause.pcTailscaleOff,
      PossibleCause.networkBlocksTailscale,
    ]);
    expect(diag.ambiguous, isTrue);
  });

  test('connect TimeoutException on Tailscale leaves phone Tailscale unknown and keeps network block possible only', () async {
    bridge.errors['pc.tail1234.ts.net'] = TimeoutException('connect timed out', const Duration(seconds: 10));
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.pcUnreachable);
    expect(diag.firstBrokenStep, DiagnosisStepId.computer);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.unknown);
    expect(diag.certainFindings, [CertainFinding.connectTimedOut]);
    expect(diag.possibleCauses, contains(PossibleCause.networkBlocksTailscale));
    expect(diag.possibleCauses, contains(PossibleCause.phoneTailscaleStalled));
    expect(diag.ambiguous, isTrue);
    expect(diag.primaryFailure?.kind, FailureKind.timeout);
  });

  test('bridge not running when tailscale serve answers HTTP 502', () async {
    bridge.errors['pc.tail1234.ts.net'] = WebSocketException(
      "Connection to 'wss://pc.tail1234.ts.net/ws' was not upgraded to websocket, HTTP status code: 502",
    );
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.bridgeNotRunning);
    expect(diag.firstBrokenStep, DiagnosisStepId.bridge);
    expect(_step(diag, DiagnosisStepId.phoneInternet), StepState.ok);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.ok);
    expect(_step(diag, DiagnosisStepId.computer), StepState.ok);
    expect(_step(diag, DiagnosisStepId.bridge), StepState.problem);
    expect(_step(diag, DiagnosisStepId.accountAndToken), StepState.unknown);
    expect(diag.primaryFailure?.httpStatus, 502);
    expect(diag.ambiguous, isFalse);
  });

  test('bridge not running on local loopback connection refused mentions adb reverse ambiguity', () async {
    bridge.errors['127.0.0.1'] = SocketException(
      'Connection refused',
      osError: OSError('Connection refused', 10061),
    );

    final diag = await connectAndDiagnose(pairing);
    expect(diag.cause, DiagnosisCause.bridgeNotRunning);
    expect(diag.firstBrokenStep, DiagnosisStepId.bridge);
    expect(_step(diag, DiagnosisStepId.computer), StepState.unknown);
    expect(diag.possibleCauses, [PossibleCause.bridgeNotRunning, PossibleCause.usbReverseMissing]);
    expect(diag.ambiguous, isTrue);
  });

  test('account refused when handshake answers HTTP 403', () async {
    bridge.errors['pc.tail1234.ts.net'] = WebSocketException(
      "Connection to 'wss://pc.tail1234.ts.net/ws' was not upgraded to websocket, HTTP status code: 403",
    );
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.accountRefused);
    expect(diag.firstBrokenStep, DiagnosisStepId.accountAndToken);
    expect(_step(diag, DiagnosisStepId.phoneInternet), StepState.ok);
    expect(_step(diag, DiagnosisStepId.phoneTailscale), StepState.ok);
    expect(_step(diag, DiagnosisStepId.computer), StepState.ok);
    expect(_step(diag, DiagnosisStepId.bridge), StepState.ok);
    expect(_step(diag, DiagnosisStepId.accountAndToken), StepState.problem);
    expect(diag.primaryFailure?.httpStatus, 403);
    expect(diag.ambiguous, isFalse);
  });

  test('token changed when bridge closes with 4401', () async {
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    client.connect(tailscalePairing);
    await settle();
    bridge.sockets.single.drop(BridgeCloseCode.unauthorized);
    await settle();

    expect(client.status.phase, BridgePhase.authFailed);
    final diag = _byId(client.status, tailscalePairing);
    expect(diag.cause, DiagnosisCause.tokenChanged);
    expect(diag.firstBrokenStep, DiagnosisStepId.accountAndToken);
    expect(_step(diag, DiagnosisStepId.bridge), StepState.ok);
    expect(_step(diag, DiagnosisStepId.accountAndToken), StepState.problem);
    expect(diag.primaryFailure?.closeCode, BridgeCloseCode.unauthorized);
    expect(diag.primaryFailure?.kind, FailureKind.authRejected);
    expect(diag.ambiguous, isFalse);
  });

  test('certificate not trusted on HandshakeException and CertificateException', () async {
    bridge.errors['pc.tail1234.ts.net'] = HandshakeException(
      'Handshake error in client',
      OSError('CERTIFICATE_VERIFY_FAILED: self signed certificate'),
    );
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.certificateUntrusted);
    expect(diag.firstBrokenStep, DiagnosisStepId.bridge);
    expect(_step(diag, DiagnosisStepId.computer), StepState.ok);
    expect(_step(diag, DiagnosisStepId.bridge), StepState.problem);
    expect(diag.primaryFailure?.kind, FailureKind.tlsHandshake);
    expect(diag.possibleCauses, [PossibleCause.certificateOrClock, PossibleCause.captivePortalOrProxy]);
    expect(diag.ambiguous, isTrue);

    final certDiag = classifyFailures([
      AddressFailure.fromError(tailscalePairing.primary, CertificateException('untrusted CA')),
    ]);
    expect(certDiag.cause, DiagnosisCause.certificateUntrusted);
    expect(certDiag.primaryFailure?.kind, FailureKind.certificate);
  });

  test('handshake timeout triggers even when a stalled socket ignores close()', () async {
    bridge.ignoreClose = true;
    client.connect(tailscalePairing);
    await Future<void>.delayed(const Duration(milliseconds: 120));

    expect((bridge.sockets.single as _StickySocket).closeCalled, isTrue);
    expect(client.status.phase, BridgePhase.waiting);
    final diag = _byId(client.status, tailscalePairing);
    expect(diag.cause, DiagnosisCause.handshakeTimeout);
    expect(diag.firstBrokenStep, DiagnosisStepId.bridge);
    expect(_step(diag, DiagnosisStepId.computer), StepState.ok);
    expect(_step(diag, DiagnosisStepId.bridge), StepState.problem);
    expect(diag.primaryFailure?.kind, FailureKind.handshakeTimeout);
  });

  test('close code 4408 during initialize also diagnoses handshake timeout', () async {
    client.connect(tailscalePairing);
    await settle();
    bridge.sockets.single.drop(BridgeCloseCode.initializeTimeout);
    await settle();

    final diag = _byId(client.status, tailscalePairing);
    expect(diag.cause, DiagnosisCause.handshakeTimeout);
    expect(diag.primaryFailure?.closeCode, BridgeCloseCode.initializeTimeout);
  });

  test('unknown error keeps every step unknown and lists possible causes', () async {
    bridge.errors['pc.tail1234.ts.net'] = FormatException('unexpected upgrade response');
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));

    final diag = await connectAndDiagnose(tailscalePairing);
    expect(diag.cause, DiagnosisCause.unknown);
    expect(diag.firstBrokenStep, isNull);
    expect(diag.steps.every((s) => s.state == StepState.unknown), isTrue);
    expect(diag.possibleCauses, contains(PossibleCause.networkBlocksTailscale));
    expect(diag.ambiguous, isTrue);
  });

  test('parseHttpStatus reads status codes without confusing ports', () {
    expect(parseHttpStatus("Connection to 'wss://pc.ts.net/ws' was not upgraded, HTTP status code: 502"), 502);
    expect(parseHttpStatus('HTTP/1.1 403 Forbidden'), 403);
    expect(parseHttpStatus('HTTP 503'), 503);
    expect(parseHttpStatus('Connection refused on port 443'), isNull);
  });

  test('connected diagnosis marks all Tailscale steps ok and never leaks token', () async {
    client.connect(tailscalePairing);
    await settle();
    bridge.sockets.single.welcome();
    await settle();

    final diag = _byId(client.status, tailscalePairing);
    expect(diag.cause, DiagnosisCause.connected);
    expect(diag.firstBrokenStep, isNull);
    expect(diag.steps.every((s) => s.state == StepState.ok), isTrue);
    expect(diag.technicalDetails.join('\n'), isNot(contains(token)));
  });

  test('stale failure from an earlier attempt is cleared when a later 4401 happens', () async {
    bridge.errors['pc.tail1234.ts.net'] = SocketException(
      'Connection refused',
      osError: OSError('Connection refused', 111),
    );
    bridge.errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    client.connect(tailscalePairing);
    await settle();
    expect(client.status.error, contains('Connection refused'));

    bridge.errors.clear();
    client.retryNow();
    await settle();
    bridge.sockets.single.drop(BridgeCloseCode.unauthorized);
    await settle();

    expect(client.status.phase, BridgePhase.authFailed);
    expect(client.status.error, 'unauthorized');
    expect(client.status.failures.single.kind, FailureKind.authRejected);
  });

  test('a real refused upgrade is recognised by its HTTP status', () async {
    for (final (status, cause) in [
      (403, DiagnosisCause.accountRefused),
      (502, DiagnosisCause.bridgeNotRunning),
    ]) {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) => (request.response..statusCode = status).close());
      final address = BridgeAddress(host: '127.0.0.1', port: server.port);
      Object? error;
      try {
        await connectIoSocket(address.webSocketUri);
      } catch (e) {
        error = e;
      }
      await server.close(force: true);
      final failure = AddressFailure.fromError(address, error!);
      expect(failure.httpStatus, status);
      expect(classifyFailures([failure]).cause, cause);
    }
  });
}
