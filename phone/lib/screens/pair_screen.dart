import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:image_picker/image_picker.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../main.dart';
import '../odysseus_api.dart';
import '../widgets/odie_character.dart';
import 'cloud_screen.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  bool busy = false;
  String? error;

  Future<void> _pair(Pairing p) async {
    setState(() {
      busy = true;
      error = null;
    });
    try {
      await appState.pair(p);
    } on OdysseusException catch (e) {
      setState(() => error = e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  static const _codeScanner = MethodChannel('odie/code_scanner');

  /// Google's code scanner first (runs in Google Play services, so it doesn't
  /// depend on Morpheus's own camera code); Morpheus's scanner page if that can't open.
  Future<void> _scan() async {
    String? raw;
    try {
      raw = await _codeScanner.invokeMethod<String>('scan');
      if (raw == null) return; // closed without scanning
    } on PlatformException catch (e) {
      final why = e.details == 200
          ? 'Google Play is still downloading its scanner. Try again in a minute, or use another way below.'
          : "Google's scanner couldn't open (${e.message ?? e.code}). Try “Other ways to scan” below.";
      setState(() => error = why);
      return;
    } on MissingPluginException {
      raw = await _builtInScanner();
    }
    if (raw == null) return;
    try {
      await _pair(Pairing.parse(raw));
    } on FormatException catch (e) {
      setState(() => error = e.message);
    }
  }

  Future<String?> _builtInScanner() =>
      Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => const _Scanner()));

  Future<void> _otherWays() async {
    final raw = await _builtInScanner();
    if (raw == null) return;
    try {
      await _pair(Pairing.parse(raw));
    } on FormatException catch (e) {
      setState(() => error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            const Spacer(),
            const Center(child: OdieCharacter(face: 'happy', size: 180)),
            const SizedBox(height: 20),
            const Text('Meet Morpheus', textAlign: TextAlign.center,
                style: TextStyle(fontSize: 28, fontWeight: FontWeight.w600)),
            const SizedBox(height: 10),
            const Text(
              'Sign in with the same Google account as your desktop app to use Morpheus anywhere, with or without your PC.',
              textAlign: TextAlign.center,
              style: TextStyle(color: muted, height: 1.5),
            ),
            if (error != null) ...[
              const SizedBox(height: 16),
              Text(error!, textAlign: TextAlign.center, style: const TextStyle(color: Color(0xFFF2A3A3))),
            ],
            const Spacer(),
            FilledButton.icon(
              // One tap: opens Google sign-in straight away (Morpheus's Worker is built in), then shows the account.
              onPressed: busy
                  ? null
                  : () {
                      final messenger = ScaffoldMessenger.of(context);
                      appState.signIn(appState.cloud.url).catchError((Object e) {
                        messenger.showSnackBar(SnackBar(content: Text('$e')));
                      });
                      Navigator.push(context, MaterialPageRoute(builder: (_) => const CloudScreen()));
                    },
              icon: const Icon(Icons.login),
              label: const Text('Sign in with Google'),
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(56)),
            ),
            const SizedBox(height: 10),
            // The older direct pairing with the desktop app's relay stays available, but out of the way.
            TextButton.icon(
              onPressed: busy ? null : _scan,
              icon: busy
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.qr_code_scanner, size: 18),
              label: Text(busy ? 'Connecting…' : 'Pair with the desktop app instead'),
            ),
            const SizedBox(height: 8),
            TextButton(
              onPressed: busy ? null : _otherWays,
              child: const Text('Other ways to scan (Morpheus\'s camera, or a photo)', style: TextStyle(color: muted)),
            ),
          ]),
        ),
      ),
    );
  }
}

class _Scanner extends StatefulWidget {
  const _Scanner();
  @override
  State<_Scanner> createState() => _ScannerState();
}

class _ScannerState extends State<_Scanner> {
  final controller = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool done = false;
  bool busy = false;
  String? note;

  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  /// Returns true if [capture] held a pairing code (and closes the scanner).
  bool _accept(BarcodeCapture? capture) {
    if (done || capture == null) return false;
    for (final b in capture.barcodes) {
      final v = b.rawValue;
      if (v != null && v.contains('"token"')) {
        done = true;
        Navigator.pop(context, v);
        return true;
      }
    }
    return false;
  }

  /// Fallback that doesn't use the live scanner: a photo from the camera app
  /// (or a picture already on the phone), read for a QR code, then deleted.
  Future<void> _fromPicture(ImageSource source) async {
    setState(() {
      busy = true;
      note = null;
    });
    XFile? shot;
    try {
      shot = await ImagePicker().pickImage(source: source, maxWidth: 2000, requestFullMetadata: false);
      if (shot == null) return;
      final capture = await controller.analyzeImage(shot.path);
      if (!_accept(capture) && mounted) {
        setState(() => note = "Couldn't find a pairing code in that picture. "
            'Fill the frame with the code and keep it sharp, then try again.');
      }
    } catch (e) {
      if (mounted) setState(() => note = 'That didn\'t work: $e');
    } finally {
      if (shot != null && source == ImageSource.camera) {
        try {
          await File(shot.path).delete(); // the photo holds the phone's keys
        } catch (_) {}
      }
      if (mounted) setState(() => busy = false);
    }
  }

  Widget _error(BuildContext context, MobileScannerException error, Widget? child) {
    final details = error.errorDetails?.message;
    return Container(
      color: ground,
      padding: const EdgeInsets.all(24),
      alignment: Alignment.center,
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Icon(Icons.no_photography_outlined, size: 48, color: muted),
        const SizedBox(height: 12),
        Text(
          error.errorCode == MobileScannerErrorCode.permissionDenied
              ? 'Morpheus needs the camera to scan. Allow it in Android Settings → Apps → Morpheus → Permissions.'
              : "The live scanner couldn't start. Use one of the buttons below instead.",
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 8),
        SelectableText('Error: ${error.errorCode.name}${details == null ? '' : ' · $details'}',
            textAlign: TextAlign.center, style: const TextStyle(fontSize: 12, color: muted)),
        const SizedBox(height: 12),
        OutlinedButton(
          onPressed: () async {
            try {
              await controller.stop();
              await controller.start();
            } catch (_) {}
          },
          child: const Text('Try the live scanner again'),
        ),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Scan pairing code')),
      body: Column(children: [
        Expanded(
          child: MobileScanner(
            controller: controller,
            onDetect: _accept,
            errorBuilder: _error,
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (note != null) ...[
              Text(note!, textAlign: TextAlign.center, style: const TextStyle(color: Color(0xFFF2A3A3))),
              const SizedBox(height: 8),
            ],
            FilledButton.icon(
              onPressed: busy ? null : () => _fromPicture(ImageSource.camera),
              icon: const Icon(Icons.photo_camera_outlined),
              label: const Text('Take a photo of the code instead'),
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(52)),
            ),
            TextButton(
              onPressed: busy ? null : () => _fromPicture(ImageSource.gallery),
              child: const Text('Choose a picture of the code'),
            ),
          ]),
        ),
      ]),
    );
  }
}
