import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../main.dart';

/// Pairs the round device (Morpheus 2 firmware) with this phone and shows how the link is doing.
class GadgetScreen extends StatefulWidget {
  const GadgetScreen({super.key});

  @override
  State<GadgetScreen> createState() => _GadgetScreenState();
}

class _GadgetScreenState extends State<GadgetScreen> {
  String _note = '';

  Future<void> _scan() async {
    String? code;
    try {
      code = await const MethodChannel('odie/code_scanner').invokeMethod<String>('scan');
    } on PlatformException catch (e) {
      setState(() => _note = e.details == 200
          ? 'Google Play is still downloading its scanner. Try again in a minute.'
          : "The scanner couldn't open (${e.message ?? e.code}).");
      return;
    }
    if (code == null) return; // closed without scanning
    final ok = await appState.gadget.pair(code);
    if (mounted) setState(() => _note = ok ? '' : "That isn't the round device's code.");
  }

  @override
  Widget build(BuildContext context) {
    final g = appState.gadget;
    return Scaffold(
      appBar: AppBar(title: const Text('Round device link')),
      body: ListenableBuilder(
        listenable: g,
        builder: (context, _) => ListView(padding: const EdgeInsets.all(20), children: [
          Text(
            g.name.isEmpty
                ? 'The round device shows a square code after you install Morpheus 2 on it. Scan it here to pair it with this phone.'
                : g.name,
            style: Theme.of(context).textTheme.titleMedium,
          ),
          const SizedBox(height: 16),
          if (g.name.isEmpty)
            FilledButton.icon(onPressed: _scan, icon: const Icon(Icons.qr_code_scanner), label: const Text('Scan the code'))
          else ...[
            Semantics(liveRegion: true, child: Text(g.status)),
            if (g.answer.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 16), child: Text(g.answer)),
            const SizedBox(height: 24),
            if (g.volume != null)
              Row(children: [
                const Icon(Icons.volume_up_outlined),
                Expanded(
                  child: Slider(
                    value: g.volume!.toDouble(),
                    max: 100,
                    divisions: 20,
                    label: 'Volume ${g.volume}%',
                    onChanged: g.connected ? g.dragVolume : null,
                    onChangeEnd: (v) => g.setVolume(v.round()),
                  ),
                ),
              ]),
            const Text('Keep Morph open while you talk to the round device. Staying connected in the background comes later.'),
            const SizedBox(height: 16),
            OutlinedButton(onPressed: g.forget, child: const Text('Forget this device')),
          ],
          if (_note.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 16), child: Text(_note)),
        ]),
      ),
    );
  }
}
