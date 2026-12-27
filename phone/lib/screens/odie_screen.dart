import 'package:flutter/material.dart';

import '../app_state.dart';
import '../main.dart';
import '../updates.dart';
import '../widgets/odie_character.dart';
import '../widgets/picture_progress.dart';
import '../widgets/device_update.dart';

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
        if (finalText.trim().isEmpty) return;  // silence ends a hands-free conversation
        appState.send(finalText, spoken: true);
      },
    );
    if (!ok && mounted) {
      setState(() => listening = false);
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('Speech recognition isn\'t available. Allow the microphone in Android settings.')));
    }
  }

  @override
  void initState() {
    super.initState();
    appState.listenAgain = () {
      if (mounted) _startListening();
    };
  }

  @override
  void dispose() {
    appState.listenAgain = null;
    super.dispose();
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
        final status = switch (appState.link) {
          Link.online => (appState.cloud.signedIn ? 'Online' : (appState.api?.pairing.where ?? 'Connected'), const Color(0xFF5FD39A)),
          Link.offline => (appState.cloud.signedIn ? 'Can\'t reach Morpheus' : 'Can\'t reach your PC', const Color(0xFFE07070)),
          Link.signInProblem => ('Sign-in problem', const Color(0xFFE07070)),
          Link.unpaired => ('Not paired', const Color(0xFFE07070)),
          Link.unknown => ('Connecting…', accent),
        };
        final face = listening ? 'listening' : appState.thinking ? 'thinking' : OdieCharacter.faceFor(pet.feeling);
        String caption, message;
        if (listening) {
          (caption, message) = ('Listening', heard.isEmpty ? 'Go ahead, I\'m listening.' : '“$heard”');
        } else if (appState.thinking) {
          (caption, message) = ('Morpheus', 'Thinking…');
        } else if (appState.link != Link.online && appState.linkDetail.isNotEmpty && last == null) {
          (caption, message) = ('Morpheus', '${appState.linkDetail}\nOdie keeps trying every 20 seconds.');
        } else if (last != null) {
          (caption, message) = ('Morpheus · ${_ago(last.time)}${last.tag.isEmpty ? '' : ' · ${last.tag}'}', last.text);
        } else {
          (caption, message) = ('Morpheus', 'Hold the button and ask me anything.');
        }

        return Padding(
          padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
          child: Column(
            children: [
              Row(
                children: [
                  const Text('Morpheus', style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700)),
                  const Spacer(),
                  Semantics(
                    button: true,
                    label: 'Connection: ${status.$1}. Double-tap to check again.',
                    excludeSemantics: true,
                    child: InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: appState.refreshLink,
                    child: Container(
                      constraints: const BoxConstraints(minHeight: 48),  // a comfortable touch target
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                      decoration: BoxDecoration(
                          color: const Color(0xFF17131C),
                          border: Border.all(color: const Color(0xFF2B2630)),
                          borderRadius: BorderRadius.circular(999)),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        Container(width: 8, height: 8, decoration: BoxDecoration(color: status.$2, shape: BoxShape.circle)),
                        const SizedBox(width: 6),
                        Text(status.$1, style: const TextStyle(fontSize: 13, color: Color(0xFFD9D2E0))),
                      ]),
                    ),
                  ),
                  ),
                ],
              ),
              if (appState.update?.available == true)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Material(
                    color: accent.withValues(alpha: .14),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: accent)),
                    child: ListTile(
                      dense: true,
                      leading: const Icon(Icons.system_update, color: accent),
                      title: Text('Morpheus build ${appState.update!.latest} is ready'),
                      subtitle: const Text('Tap to download. Android then asks you to tap Install.'),
                      onTap: () => openUpdate(appState.update!),
                    ),
                  ),
                ),
              PictureProgress(making: appState.making),
              DeviceUpdateNote(update: appState.deviceUpdate),
              if (appState.needsYou.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Material(
                    color: panel,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12), side: const BorderSide(color: accent, width: 2)),
                    child: ListTile(
                      leading: const Icon(Icons.pan_tool_alt_outlined, color: accent),
                      title: Text('Needs you (${appState.needsYou.length})'),
                      subtitle: const Text('Waiting for your OK'),
                      trailing: const Icon(Icons.chevron_right),
                      onTap: () => showModalBottomSheet(context: context, showDragHandle: true, builder: (_) => const NeedsYouSheet()),
                    ),
                  ),
                ),
              const SizedBox(height: 8),
              OdieCharacter(face: face, size: 210),
              const SizedBox(height: 8),
              Flexible(
                // Screen readers announce new replies here when Morpheus isn't reading them aloud itself.
                child: Semantics(
                  liveRegion: !appState.speakReplies,
                  child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
                  decoration: BoxDecoration(
                      color: panel, border: Border.all(color: line), borderRadius: BorderRadius.circular(16)),
                  child: SingleChildScrollView(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(caption, style: const TextStyle(fontSize: 12, color: muted)),
                      const SizedBox(height: 6),
                      Text(message, style: const TextStyle(fontSize: 17, height: 1.4)),
                    ]),
                  ),
                ),
                ),
              ),
              const Spacer(),
              Semantics(
                button: true,
                label: listening ? 'Listening. Double-tap to send.' : 'Talk to Morpheus. Double-tap to start, or touch and hold while you speak.',
                child: GestureDetector(
                  onLongPressStart: (_) => _startListening(),
                  onLongPressEnd: (_) => _stopListening(),
                  onTap: () => listening ? _stopListening() : _startListening(),
                  child: AnimatedContainer(
                    duration: const Duration(milliseconds: 150),
                    width: 96,
                    height: 96,
                    decoration: BoxDecoration(
                      color: listening ? Colors.white : accent,
                      shape: BoxShape.circle,
                      boxShadow: listening ? [BoxShadow(color: accent.withValues(alpha: .6), blurRadius: 24)] : null,
                    ),
                    child: Icon(listening ? Icons.graphic_eq : Icons.mic_none, size: 36, color: onAccent),
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Text(listening ? 'Let go to send' : 'Hold to talk', style: const TextStyle(fontSize: 14, color: muted)),
            ],
          ),
        );
      },
    );
  }

  static String _ago(DateTime t) {
    final m = DateTime.now().difference(t).inMinutes;
    return m < 1 ? 'just now' : m < 60 ? '$m min ago' : m < 1440 ? '${m ~/ 60} h ago' : '${m ~/ 1440} d ago';
  }
}

/// Actions Morpheus or Studio proposed (send an email, install a skill). Nothing happens without Approve.
class NeedsYouSheet extends StatelessWidget {
  const NeedsYouSheet({super.key});

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: appState,
        builder: (context, _) {
          final items = appState.needsYou;
          if (items.isEmpty) {
            return const Padding(padding: EdgeInsets.all(24), child: Text('All done. Nothing is waiting for you.'));
          }
          return ListView(
            shrinkWrap: true,
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 24),
            children: [
              for (final a in items)
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text('${a['summary']}', style: const TextStyle(fontSize: 16, height: 1.35)),
                      if ('${a['details'] ?? ''}'.isNotEmpty) ...[
                        const SizedBox(height: 8),
                        // Everything the card covers, so nothing is approved unseen.
                        ConstrainedBox(
                          constraints: const BoxConstraints(maxHeight: 260),
                          child: SingleChildScrollView(
                            child: SelectableText('${a['details']}', style: const TextStyle(fontSize: 14, height: 1.4)),
                          ),
                        ),
                      ],
                      const SizedBox(height: 10),
                      Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                        TextButton(
                          onPressed: () => _decide(context, '${a['id']}', false),
                          child: Text('Deny', semanticsLabel: 'Deny: ${a['summary']}'),
                        ),
                        const SizedBox(width: 8),
                        FilledButton(
                          onPressed: () => _decide(context, '${a['id']}', true),
                          child: Text('Approve', semanticsLabel: 'Approve: ${a['summary']}'),
                        ),
                      ]),
                    ]),
                  ),
                ),
            ],
          );
        },
      );

  Future<void> _decide(BuildContext context, String id, bool approve) async {
    final messenger = ScaffoldMessenger.of(context);
    final msg = await appState.decide(id, approve);
    messenger.showSnackBar(SnackBar(content: Text(msg)));
  }
}
