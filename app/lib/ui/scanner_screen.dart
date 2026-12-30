/// Reads a QR code with the camera. By default parses a bridge pairing URL
/// and pops with a [Pairing]; callers can supply [parseCode] to reuse the
/// scanner for other codes (such as `kumanda-terminal:1:<key>`).
library;

import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../l10n/strings.dart';
import '../protocol/pairing.dart';
import 'format.dart';

class ScannerScreen extends StatefulWidget {
  const ScannerScreen({
    super.key,
    this.parseCode,
    this.title,
    this.hint,
    this.invalidCodeMessage,
  });

  /// Custom parser; throws [FormatException] for rejected codes.
  final Object? Function(String raw)? parseCode;
  final String? title;
  final String? hint;
  final String? invalidCodeMessage;

  @override
  State<ScannerScreen> createState() => _ScannerScreenState();
}

class _ScannerScreenState extends State<ScannerScreen> {
  final _controller = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool _done = false;
  String? _lastRejected;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _onDetect(BarcodeCapture capture) {
    if (_done) return;
    for (final barcode in capture.barcodes) {
      final value = barcode.rawValue;
      if (value == null || value.isEmpty) continue;
      try {
        final parsed = widget.parseCode != null
            ? widget.parseCode!(value)
            : Pairing.fromPairingUrl(value);
        _done = true;
        Navigator.of(context).pop(parsed);
        return;
      } on FormatException {
        if (value != _lastRejected) {
          _lastRejected = value; // say it once per code, not on every frame
          showError(context, widget.invalidCodeMessage ?? S.notAPairingCode);
        }
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title ?? S.scannerTitle),
        actions: [
          IconButton(
            tooltip: S.torch,
            icon: const Icon(Icons.flashlight_on_outlined),
            onPressed: () => _controller.toggleTorch(),
          ),
        ],
      ),
      body: Stack(
        fit: StackFit.expand,
        children: [
          MobileScanner(
            controller: _controller,
            onDetect: _onDetect,
            errorBuilder: (context, error) => _ScannerError(error),
          ),
          IgnorePointer(
            child: Center(
              child: Container(
                width: 260,
                height: 260,
                decoration: BoxDecoration(
                  border: Border.all(color: Colors.white, width: 3),
                  borderRadius: BorderRadius.circular(16),
                ),
              ),
            ),
          ),
          Align(
            alignment: Alignment.bottomCenter,
            child: SafeArea(
              child: Container(
                margin: const EdgeInsets.all(24),
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                decoration: BoxDecoration(color: Colors.black54, borderRadius: BorderRadius.circular(12)),
                child: Text(
                  widget.hint ?? S.scannerHint,
                  textAlign: TextAlign.center,
                  style: theme.textTheme.bodyMedium?.copyWith(color: Colors.white),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _ScannerError extends StatelessWidget {
  const _ScannerError(this.error);

  final MobileScannerException error;

  @override
  Widget build(BuildContext context) {
    final text = error.errorCode == MobileScannerErrorCode.permissionDenied
        ? S.cameraDenied
        : S.cameraFailed(error.errorDetails?.message ?? error.errorCode.name);
    return ColoredBox(
      color: Colors.black,
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.no_photography_outlined, color: Colors.white, size: 48),
              const SizedBox(height: 16),
              Text(text, textAlign: TextAlign.center, style: const TextStyle(color: Colors.white)),
            ],
          ),
        ),
      ),
    );
  }
}
