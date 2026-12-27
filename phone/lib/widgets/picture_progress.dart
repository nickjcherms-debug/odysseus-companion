import 'package:flutter/material.dart';

import '../main.dart';

const _steps = {
  'waiting': 'Waiting for the chat to finish',
  'checking': 'Checking the request',
  'unloading_ollama': 'Making room on the graphics card',
  'loading_flux': 'Loading the picture model',
  'loading_wan': 'Loading the video model',
  'rendering': 'Drawing',
  'ready': 'Ready on your PC',
  'failed': "It didn't work. Morph on your PC says why",
};

/// What the PC's graphics card is making right now. Nothing when it isn't making anything.
class PictureProgress extends StatelessWidget {
  const PictureProgress({super.key, required this.making});
  final Map<String, dynamic>? making;

  @override
  Widget build(BuildContext context) {
    final step = _steps[making?['step']];
    if (step == null) return const SizedBox.shrink();
    final done = making!['step'] == 'ready' || making!['step'] == 'failed';
    final progress = making!['progress'];
    return Card(
      color: panel,
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(making!['kind'] == 'video' ? 'Your video' : 'Your picture', style: const TextStyle(fontWeight: FontWeight.w600)),
          Text(step, style: const TextStyle(color: muted)),
          if (!done)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: LinearProgressIndicator(value: making!['step'] == 'rendering' && progress is num ? progress.toDouble() : null, color: accent),
            ),
        ]),
      ),
    );
  }
}
