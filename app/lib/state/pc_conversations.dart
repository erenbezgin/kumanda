/// The PC's own Claude conversations, looked up again while a screen shows them.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../protocol/conversation_models.dart';
import '../protocol/jsonrpc.dart';
import 'bridge_store.dart';
import 'providers.dart';

const conversationListInterval = Duration(seconds: 20);

class PcConversations {
  const PcConversations({this.items = const [], this.loaded = false, this.unsupported = false, this.error});

  final List<PcConversation> items;
  final bool loaded;

  /// The bridge is older than this feature.
  final bool unsupported;
  final Object? error;
}

final pcConversationsProvider = NotifierProvider.autoDispose<PcConversationsNotifier, PcConversations>(
  PcConversationsNotifier.new,
);

class PcConversationsNotifier extends Notifier<PcConversations> {
  bool _loading = false;

  @override
  PcConversations build() {
    final timer = Timer.periodic(conversationListInterval, (_) => unawaited(refresh()));
    ref.onDispose(timer.cancel);
    ref.listen(bridgeStatusProvider.select((s) => s.isConnected), (previous, connected) {
      if (connected) unawaited(refresh());
    });
    Future.microtask(refresh);
    return const PcConversations();
  }

  Future<void> refresh() async {
    if (_loading || !ref.mounted || !ref.read(bridgeStatusProvider).isConnected) return;
    _loading = true;
    try {
      final items = await ref.read(bridgeStoreProvider.notifier).listConversations();
      if (ref.mounted) state = PcConversations(items: items, loaded: true);
    } on RpcException catch (e) {
      if (!ref.mounted) return;
      state = PcConversations(items: state.items, loaded: true, unsupported: e.code == -32601, error: e);
    } catch (e) {
      if (ref.mounted) state = PcConversations(items: state.items, loaded: state.loaded, error: e);
    } finally {
      _loading = false;
    }
  }
}
