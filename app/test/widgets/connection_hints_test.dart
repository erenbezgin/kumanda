import 'package:flutter_test/flutter_test.dart';
import 'package:kumanda/l10n/strings.dart';
import 'package:kumanda/protocol/bridge_client.dart';
import 'package:kumanda/ui/widgets/connection_banner.dart';

import '../support/fake_bridge.dart';

void main() {
  const waiting = BridgeStatus(BridgePhase.waiting, error: 'https://pc.tail1234.ts.net: Failed host lookup');

  test('a Tailscale pairing that cannot connect asks whether Tailscale is on', () {
    expect(connectionHints(waiting, tailscalePairing), [S.tailscaleHint, S.connectionHelp]);
  });

  test('a refused Tailscale account gets its own hint', () {
    const forbidden = BridgeStatus(
      BridgePhase.waiting,
      error: "https://pc.tail1234.ts.net: Connection to 'https://pc.tail1234.ts.net:0/ws#' was not upgraded "
          'to websocket, HTTP status code: 403 · 127.0.0.1:8765: Connection refused',
    );
    expect(connectionHints(forbidden, tailscalePairing).first, S.tailscaleForbidden);
  });

  test('local-only pairings and other phases get no Tailscale hint', () {
    expect(connectionHints(waiting, pairing), [S.connectionHelp]);
    expect(connectionHints(const BridgeStatus(BridgePhase.connecting), tailscalePairing), isEmpty);
    expect(connectionHints(const BridgeStatus(BridgePhase.connected), tailscalePairing), isEmpty);
  });
}
