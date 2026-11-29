/// Riverpod providers that connect the protocol layer to the UI.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../protocol/bridge_client.dart';
import '../protocol/pairing.dart';
import 'pairing_storage.dart';

final bridgeClientProvider = Provider<BridgeClient>((ref) {
  final client = BridgeClient();
  ref.onDispose(client.dispose);
  return client;
});

final pairingStorageProvider = Provider<PairingStorage>((ref) => const SecurePairingStorage());

/// The saved pairing; null until the user pairs with a bridge.
final pairingProvider = AsyncNotifierProvider<PairingNotifier, Pairing?>(PairingNotifier.new);

class PairingNotifier extends AsyncNotifier<Pairing?> {
  @override
  Future<Pairing?> build() => ref.watch(pairingStorageProvider).read();

  Future<void> save(Pairing pairing) async {
    await ref.read(pairingStorageProvider).write(pairing);
    state = AsyncData(pairing);
  }

  Future<void> forget() async {
    await ref.read(pairingStorageProvider).delete();
    state = const AsyncData(null);
  }
}

final bridgeStatusProvider = NotifierProvider<BridgeStatusNotifier, BridgeStatus>(BridgeStatusNotifier.new);

class BridgeStatusNotifier extends Notifier<BridgeStatus> {
  @override
  BridgeStatus build() {
    final client = ref.watch(bridgeClientProvider);
    final subscription = client.statusChanges.listen((status) => state = status);
    ref.onDispose(subscription.cancel);
    return client.status;
  }
}
