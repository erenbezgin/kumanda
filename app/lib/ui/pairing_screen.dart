/// First screen: pair with a bridge by QR code or by typing address and token.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../l10n/strings.dart';
import '../protocol/pairing.dart';
import '../state/providers.dart';
import 'format.dart';
import 'scanner_screen.dart';

class PairingScreen extends ConsumerStatefulWidget {
  const PairingScreen({super.key});

  @override
  ConsumerState<PairingScreen> createState() => _PairingScreenState();
}

class _PairingScreenState extends ConsumerState<PairingScreen> {
  final _address = TextEditingController(text: S.addressHint);
  final _token = TextEditingController();
  bool _obscure = true;
  bool _saving = false;
  String? _addressError;
  String? _tokenError;

  @override
  void dispose() {
    _address.dispose();
    _token.dispose();
    super.dispose();
  }

  Future<void> _scan() async {
    final pairing = await Navigator.of(context).push<Pairing>(
      MaterialPageRoute(builder: (_) => const ScannerScreen()),
    );
    if (pairing != null) await _save(pairing);
  }

  Future<void> _connect() async {
    final address = Pairing.checkAddress(_address.text);
    final token = _token.text.trim();
    final tokenNeeded = token.isNotEmpty || !address.hasToken;
    setState(() {
      _addressError = address.valid ? null : S.invalidAddress;
      _tokenError = tokenNeeded && !Pairing.looksLikeToken(token) ? S.invalidToken : null;
    });
    if (_addressError != null || _tokenError != null) return;
    await _save(Pairing.fromAddress(_address.text, token));
  }

  Future<void> _save(Pairing pairing) async {
    setState(() => _saving = true);
    try {
      await ref.read(pairingProvider.notifier).save(pairing);
    } catch (_) {
      if (mounted) showError(context, S.pairingSaveFailed);
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text(S.pairingTitle)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(24),
          children: [
            Icon(Icons.settings_remote, size: 64, color: theme.colorScheme.primary),
            const SizedBox(height: 16),
            Text(S.pairingIntro, style: theme.textTheme.bodyLarge, textAlign: TextAlign.center),
            const SizedBox(height: 24),
            FilledButton.icon(
              onPressed: _saving ? null : _scan,
              icon: const Icon(Icons.qr_code_scanner),
              label: const Text(S.scanQr),
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
            ),
            const SizedBox(height: 24),
            Row(
              children: [
                const Expanded(child: Divider()),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Text(S.orTypeIt, style: theme.textTheme.bodySmall),
                ),
                const Expanded(child: Divider()),
              ],
            ),
            const SizedBox(height: 24),
            TextField(
              controller: _address,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: InputDecoration(
                labelText: S.addressLabel,
                hintText: S.addressHint,
                helperText: S.addressHelper,
                errorText: _addressError,
              ),
            ),
            const SizedBox(height: 16),
            TextField(
              controller: _token,
              obscureText: _obscure,
              autocorrect: false,
              enableSuggestions: false,
              decoration: InputDecoration(
                labelText: S.tokenLabel,
                helperText: S.tokenHelper,
                errorText: _tokenError,
                errorMaxLines: 2,
                suffixIcon: IconButton(
                  tooltip: _obscure ? S.showToken : S.hideToken,
                  icon: Icon(_obscure ? Icons.visibility : Icons.visibility_off),
                  onPressed: () => setState(() => _obscure = !_obscure),
                ),
              ),
              onSubmitted: (_) => _connect(),
            ),
            const SizedBox(height: 24),
            OutlinedButton(
              onPressed: _saving ? null : _connect,
              style: OutlinedButton.styleFrom(minimumSize: const Size.fromHeight(48)),
              child: const Text(S.connect),
            ),
          ],
        ),
      ),
    );
  }
}
