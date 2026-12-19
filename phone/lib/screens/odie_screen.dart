import 'package:flutter/material.dart';

import '../app_state.dart';
import '../main.dart';
import '../widgets/owl.dart';

class OdieScreen extends StatefulWidget {
  const OdieScreen({super.key});
  @override
  State<OdieScreen> createState() => _OdieScreenState();
}

class _OdieScreenState extends State<OdieScreen> {
  bool listening = false;
  String heard = '';

  Future<void> _startListening() async {
    if (listening || appState.thinking) return;
    setState(() {
      listening = true;
      heard = '';
    });
    final ok = await appState.voice.start(
      (words) => setState(() => heard = words),
      (finalText) {
        if (!mounted) return;
        setState(() => listening = false);
        appState.send(finalText, spoken: true);
      },
    );
    if (!ok && mounted) {
      setState(() => listening = false);
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('Speech recognition isn\'t available. Allow the microphone in Android settings.')));
    }
  }

  Future<void> _stopListening() async {
    if (listening) await appState.voice.stop();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        final pet = appState.pet;
        final last = appState.messages.where((m) => !m.fromUser).lastOrNull;
        final lastYou = appState.messages.where((m) => m.fromUser).lastOrNull;
        final status = switch (appState.link) {
          Link.online => (appState.cloud.signedIn ? 'Odie cloud' : (appState.api?.pairing.where ?? 'Connected'), const Color(0xFF5FD39A)),
          Link.offline => (appState.cloud.signedIn ? 'Can\'t reach Odie' : 'Can\'t reach your PC', const Color(0xFFE07070)),
          Link.signInProblem => ('Sign-in problem', const Color(0xFFE07070)),
          Link.unpaired => ('Not paired', const Color(0xFFE07070)),
          Link.unknown => ('Connecting…', accent),
        };
        String line;
        if (listening) {
          line = heard.isEmpty ? 'Listening…' : '“$heard”';
        } else if (appState.thinking) {
          line = 'Thinking…';
        } else if (appState.link != Link.online && appState.linkDetail.isNotEmpty && last == null) {
          line = '${appState.linkDetail}\nOdie keeps trying every 20 seconds.';
        } else if (last != null) {
          line = last.text;
        } else {
          line = 'Hold the button and ask me anything.';
        }

        return Padding(
          padding: const EdgeInsets.fromLTRB(18, 16, 18, 16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Text('Odie', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
                  const Spacer(),
                  InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: appState.refreshLink,
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      decoration: BoxDecoration(
                          color: const Color(0xFF14223A), borderRadius: BorderRadius.circular(999)),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        Container(
                            width: 8,
                            height: 8,
                            decoration: BoxDecoration(color: status.$2, shape: BoxShape.circle)),
                        const SizedBox(width: 6),
                        Text(status.$1, style: const TextStyle(fontSize: 12, color: Color(0xFFB8C4D6))),
                      ]),
                    ),
                  ),
                ],
              ),
              if (appState.update?.available == true)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text('A new Odie build is ready: Settings → App updates',
                      textAlign: TextAlign.center, style: const TextStyle(fontSize: 12, color: accent)),
                ),
              const SizedBox(height: 16),
              Center(
                child: Container(
                  width: 200,
                  height: 200,
                  decoration: BoxDecoration(
                    color: panel,
                    shape: BoxShape.circle,
                    border: Border.all(color: listening ? Colors.white : accent, width: 3),
                  ),
                  alignment: Alignment.center,
                  child: Owl(feeling: pet.feeling, listening: listening, size: 140),
                ),
              ),
              const SizedBox(height: 16),
              Text('Odie is ${pet.feeling}',
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w600)),
              const SizedBox(height: 6),
              Expanded(
                child: SingleChildScrollView(
                  child: Text(line,
                      textAlign: TextAlign.center,
                      style: const TextStyle(fontSize: 15, height: 1.5, color: Color(0xFFB8C4D6))),
                ),
              ),
              const SizedBox(height: 12),
              Row(children: [
                _meter('Mood', pet.mood, accent),
                const SizedBox(width: 8),
                _meter('Energy', pet.energy, const Color(0xFF5FB8D3)),
                const SizedBox(width: 8),
                _meter('Chattiness', pet.chattiness, const Color(0xFF9C8CF0)),
              ]),
              if (lastYou != null) ...[
                const SizedBox(height: 8),
                Text('You: ${lastYou.text}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 13, color: muted)),
              ],
              const SizedBox(height: 14),
              Semantics(
                button: true,
                label: 'Hold to talk to Odie',
                child: GestureDetector(
                  onLongPressStart: (_) => _startListening(),
                  onLongPressEnd: (_) => _stopListening(),
                  onTap: () => listening ? _stopListening() : _startListening(),
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 150),
                    height: 64,
                    decoration: BoxDecoration(
                      color: listening ? Colors.white : accent,
                      borderRadius: BorderRadius.circular(32),
                    ),
                    alignment: Alignment.center,
                    child: Row(mainAxisSize: MainAxisSize.min, children: [
                      Icon(listening ? Icons.graphic_eq : Icons.mic, color: const Color(0xFF1A1206)),
                      const SizedBox(width: 10),
                      Text(
                        listening ? 'Listening — let go to send' : 'Hold to talk',
                        style: const TextStyle(
                            color: Color(0xFF1A1206), fontSize: 16, fontWeight: FontWeight.w600),
                      ),
                    ]),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _meter(String label, double value, Color color) => Expanded(
        child: Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(color: panel, borderRadius: BorderRadius.circular(10)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: const TextStyle(fontSize: 12, color: muted)),
            const SizedBox(height: 6),
            ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: value.clamp(0.0, 1.0),
                minHeight: 6,
                color: color,
                backgroundColor: const Color(0xFF1F2B3E),
              ),
            ),
          ]),
        ),
      );
}
