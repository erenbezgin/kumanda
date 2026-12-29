/// Riverpod providers that connect the protocol layer to the UI.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../notifications/notification_controller.dart';
import '../notifications/notification_platform.dart';
import '../protocol/bridge_client.dart';
import '../protocol/pairing.dart';
import '../ui/files/file_transfer.dart';
import 'pairing_storage.dart';
import 'terminal_key_platform.dart';

final bridgeClientProvider = Provider<BridgeClient>((ref) {
  final client = BridgeClient();
  ref.onDispose(client.dispose);
  return client;
});

final notificationPlatformProvider = Provider<NotificationPlatform>((ref) {
  final platform = MethodChannelNotificationPlatform();
  ref.onDispose(platform.dispose);
  return platform;
});

final fileTransferPlatformProvider = Provider<FileTransferPlatform>(
  (ref) => const MethodChannelFileTransferPlatform(),
);

final terminalKeyPlatformProvider = Provider<TerminalKeyPlatform>((ref) {
  final platform = MethodChannelTerminalKeyPlatform();
  ref.onDispose(platform.dispose);
  return platform;
});

final notificationControllerProvider = Provider<NotificationController>((ref) {
  final controller = NotificationController(ref);
  ref.onDispose(controller.dispose);
  return controller;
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
    // Deleting the bridge pairing also deletes the terminal key (best effort).
    try {
      await ref.read(terminalKeyPlatformProvider).deleteKey();
    } catch (_) {}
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
