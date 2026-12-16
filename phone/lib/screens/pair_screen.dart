import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import '../main.dart';
import '../odysseus_api.dart';
import '../widgets/owl.dart';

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

  Future<void> _scan() async {
    final raw = await Navigator.of(context).push<String>(MaterialPageRoute(builder: (_) => const _Scanner()));
    if (raw == null) return;
    try {
      await _pair(Pairing.parse(raw));
    } on FormatException catch (e) {
      setState(() => error = e.message);
    }
  }

  Future<void> _manual() async {
    final host = TextEditingController();
    final port = TextEditingController(text: '7000');
    final token = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Enter pairing details'),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: host, decoration: const InputDecoration(labelText: 'PC address (100.x.y.z)')),
            TextField(controller: port, decoration: const InputDecoration(labelText: 'Port'),
                keyboardType: TextInputType.number),
            TextField(controller: token, decoration: const InputDecoration(labelText: 'Token (ody_…)')),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Pair')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await _pair(Pairing.checked(
          host: host.text.trim(), port: int.tryParse(port.text.trim()) ?? 0, token: token.text.trim()));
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
            const Center(child: Owl(feeling: 'curious', size: 160)),
            const SizedBox(height: 20),
            const Text('Meet Odie', textAlign: TextAlign.center,
                style: TextStyle(fontSize: 28, fontWeight: FontWeight.w600)),
            const SizedBox(height: 10),
            const Text(
              'On your PC, open the Odysseus desktop app, go to Phone, and press “Show pairing code”. '
              'Then scan the QR code here. Turn on Tailscale on this phone to use Odie away from home.',
              textAlign: TextAlign.center,
              style: TextStyle(color: muted, height: 1.5),
            ),
            if (error != null) ...[
              const SizedBox(height: 16),
              Text(error!, textAlign: TextAlign.center, style: const TextStyle(color: Color(0xFFF2A3A3))),
            ],
            const Spacer(),
            FilledButton.icon(
              onPressed: busy ? null : _scan,
              icon: busy
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.qr_code_scanner),
              label: Text(busy ? 'Connecting…' : 'Scan pairing code'),
              style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(56)),
            ),
            const SizedBox(height: 8),
            TextButton(onPressed: busy ? null : _manual, child: const Text('Type the details instead')),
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
  bool done = false;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Scan pairing code')),
      body: MobileScanner(
        onDetect: (capture) {
          if (done) return;
          for (final b in capture.barcodes) {
            final v = b.rawValue;
            if (v != null && v.contains('"token"')) {
              done = true;
              Navigator.pop(context, v);
              return;
            }
          }
        },
      ),
    );
  }
}
