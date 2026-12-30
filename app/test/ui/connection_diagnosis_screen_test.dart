import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/protocol/connection_diagnosis.dart';
import 'package:kumanda/protocol/jsonrpc.dart';
import 'package:kumanda/protocol/pairing.dart';
import 'package:kumanda/protocol/transport.dart';
import 'package:kumanda/state/bridge_store.dart';
import 'package:kumanda/state/pairing_storage.dart';
import 'package:kumanda/state/providers.dart';
import 'package:kumanda/ui/theme.dart';
import 'package:kumanda/ui/connection_diagnosis_screen.dart';
import 'package:kumanda/ui/widgets/connection_banner.dart';

import '../support/fake_bridge.dart';

class _ScriptedBridge {
  final Map<String, Object> errors = {};
  final List<FakeSocket> sockets = [];

  Future<BridgeSocket> connect(Uri uri) async {
    final error = errors[uri.host];
    if (error != null) throw error;
    final socket = FakeSocket();
    sockets.add(socket);
    return socket;
  }
}

Future<void> _flush(WidgetTester tester) async {
  for (var i = 0; i < 12; i++) {
    // Cancelling a finished stream completes outside the fake clock.
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    await tester.pump(const Duration(milliseconds: 5));
  }
}

BridgeClient? _client;

/// [testWidgets] that stops the client's retry timer before the pending-timer check.
void _diagnosisTest(String description, WidgetTesterCallback body) => testWidgets(description, (tester) async {
  await body(tester);
  await _client?.disconnect();
  _client = null;
  await _flush(tester);
});

Future<BridgeClient> _pumpDiagnosis(
  WidgetTester tester, {
  required _ScriptedBridge bridge,
  Pairing activePairing = tailscalePairing,
  bool viaBanner = false,
}) async {
  // Tall enough for the lazy list to build every step of the chain.
  tester.view.physicalSize = const Size(1200, 6000);
  addTearDown(tester.view.resetPhysicalSize);
  final client = _client = BridgeClient(connector: bridge.connect, backoff: const [Duration(hours: 1)]);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        bridgeClientProvider.overrideWithValue(client),
        pairingStorageProvider.overrideWithValue(MemoryPairingStorage(activePairing)),
      ],
      child: MaterialApp(
        theme: buildTheme(Brightness.dark),
        home: Consumer(
          builder: (context, ref, _) {
            ref.watch(bridgeStoreProvider);
            return viaBanner
                ? const Scaffold(body: Column(children: [ConnectionBanner()]))
                : const ConnectionDiagnosisScreen();
          },
        ),
      ),
    ),
  );
  await _flush(tester);
  return client;
}

Finder _stepFinder(DiagnosisStepId id) => find.byKey(ValueKey('diag-step-${id.name}'));

Future<void> _tapVisible(WidgetTester tester, Finder finder, {double delta = 120}) async {
  await tester.scrollUntilVisible(finder, delta, scrollable: find.byType(Scrollable).first);
  await tester.ensureVisible(finder);
  await tester.tap(finder);
}

Finder _selectableContaining(String text) =>
    find.byWidgetPredicate((w) => w is SelectableText && (w.data ?? '').contains(text));

void main() {
  _diagnosisTest('banner Neden? button opens diagnosis screen and updates live on retry', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = WebSocketException(
        "Connection to 'wss://pc.tail1234.ts.net/ws' was not upgraded to websocket, HTTP status code: 502",
      )
      ..errors['127.0.0.1'] = SocketException(
        'Connection refused',
        osError: OSError('Connection refused', 111),
      );
    await _pumpDiagnosis(tester, bridge: bridge, viaBanner: true);

    expect(find.text(S.whyButton), findsOneWidget);
    await tester.tap(find.text(S.whyButton));
    await tester.pumpAndSettle();

    expect(find.byType(ConnectionDiagnosisScreen), findsOneWidget);
    expect(find.text(S.diagCauseTitle(DiagnosisCause.bridgeNotRunning)), findsOneWidget);
    expect(find.descendant(of: _stepFinder(DiagnosisStepId.phoneInternet), matching: find.text(S.diagStepOk)), findsOneWidget);
    expect(find.descendant(of: _stepFinder(DiagnosisStepId.phoneTailscale), matching: find.text(S.diagStepOk)), findsOneWidget);
    expect(find.descendant(of: _stepFinder(DiagnosisStepId.computer), matching: find.text(S.diagStepOk)), findsOneWidget);
    expect(find.descendant(of: _stepFinder(DiagnosisStepId.bridge), matching: find.text(S.diagStepProblem)), findsOneWidget);
    expect(find.descendant(of: _stepFinder(DiagnosisStepId.accountAndToken), matching: find.text(S.diagStepUnknown)), findsOneWidget);

    // Technical detail starts folded and reveals per-address lines when opened, never leaking token.
    expect(_selectableContaining('webSocket · HTTP 502'), findsNothing);
    await _tapVisible(tester, find.text(S.diagTechnicalTitle));
    await tester.pumpAndSettle();
    expect(_selectableContaining('webSocket · HTTP 502'), findsOneWidget);
    expect(find.textContaining(token), findsNothing);

    // Bridge comes back: tapping "Tekrar dene" connects and updates the screen live.
    bridge.errors.clear();
    await _tapVisible(tester, find.text(S.retry), delta: -120);
    await _flush(tester);
    bridge.sockets.single.welcome();
    await _flush(tester);

    expect(find.text(S.diagConnectedTitle), findsOneWidget);
    for (final step in DiagnosisStepId.values) {
      expect(find.descendant(of: _stepFinder(step), matching: find.text(S.diagStepOk)), findsOneWidget);
    }
  });

  _diagnosisTest('no network highlights phone internet step', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = SocketException(
        'Network is unreachable',
        osError: OSError('Network is unreachable', 101),
      )
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.noNetwork)), findsOneWidget);
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.phoneInternet), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.text(S.diagCertainFinding(CertainFinding.networkUnavailable, classifyFailures(const []))), findsOneWidget);
  });

  _diagnosisTest('Tailscale off on phone lists ordered possible causes without certain network block claim', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = SocketException(
        "Failed host lookup: 'pc.tail1234.ts.net'",
        osError: OSError('No address associated with hostname', 7),
      )
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.tailscaleOffOnPhone)), findsOneWidget);
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.phoneTailscale), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.text(S.diagCertainLabel), findsOneWidget);
    expect(find.text(S.diagPossibleLabel), findsOneWidget);
    expect(find.textContaining(S.diagPossibleCause(PossibleCause.networkBlocksTailscale)), findsOneWidget);
    expect(find.textContaining('engelliyor olabilir'), findsWidgets);
  });

  _diagnosisTest('PC unreachable highlights computer step and lists PC off / Tailscale off / possible block', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = SocketException(
        'No route to host',
        osError: OSError('No route to host', 113),
      )
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.pcUnreachable)), findsOneWidget);
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.phoneTailscale), matching: find.text(S.diagStepOk)),
      findsOneWidget,
    );
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.computer), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.textContaining(S.diagPossibleCause(PossibleCause.pcOffOrAsleep)), findsOneWidget);
    expect(find.textContaining(S.diagPossibleCause(PossibleCause.pcTailscaleOff)), findsOneWidget);
    expect(find.textContaining(S.diagPossibleCause(PossibleCause.networkBlocksTailscale)), findsOneWidget);
  });

  _diagnosisTest('account refused (403) highlights account and token step', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = WebSocketException(
        "Connection to 'wss://pc.tail1234.ts.net/ws' was not upgraded to websocket, HTTP status code: 403",
      )
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.accountRefused)), findsOneWidget);
    for (final step in [
      DiagnosisStepId.phoneInternet,
      DiagnosisStepId.phoneTailscale,
      DiagnosisStepId.computer,
      DiagnosisStepId.bridge,
    ]) {
      expect(find.descendant(of: _stepFinder(step), matching: find.text(S.diagStepOk)), findsOneWidget);
    }
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.accountAndToken), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.textContaining('allowed_logins'), findsOneWidget);
  });

  _diagnosisTest('token changed (4401) highlights account and token step and offers re-pair button', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);
    bridge.sockets.single.drop(BridgeCloseCode.unauthorized);
    await _flush(tester);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.tokenChanged)), findsOneWidget);
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.accountAndToken), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.text(S.repair), findsOneWidget);
    expect(find.textContaining(token), findsNothing);
  });

  _diagnosisTest('certificate untrusted highlights bridge step without suggesting bypass', (tester) async {
    final bridge = _ScriptedBridge()
      ..errors['pc.tail1234.ts.net'] = HandshakeException(
        'Handshake error in client',
        OSError('CERTIFICATE_VERIFY_FAILED: self signed certificate'),
      )
      ..errors['127.0.0.1'] = SocketException('Connection refused', osError: OSError('Connection refused', 111));
    await _pumpDiagnosis(tester, bridge: bridge);

    expect(find.text(S.diagCauseTitle(DiagnosisCause.certificateUntrusted)), findsOneWidget);
    expect(
      find.descendant(of: _stepFinder(DiagnosisStepId.bridge), matching: find.text(S.diagStepProblem)),
      findsOneWidget,
    );
    expect(find.textContaining('güvenilmeyen sertifikayı kabul etmez'), findsOneWidget);
    expect(find.textContaining('tarih ve saat'), findsOneWidget);
  });
}
