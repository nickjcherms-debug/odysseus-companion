import 'package:flutter/material.dart';

import '../main.dart';
import '../widgets/odie_character.dart';
import '../widgets/picture_progress.dart';
import '../widgets/search_results.dart';

class ChatScreen extends StatefulWidget {
  const ChatScreen({super.key});
  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _text = TextEditingController();
  final _scroll = ScrollController();

  void _send() {
    final t = _text.text;
    if (t.trim().isEmpty) return;
    _text.clear();
    appState.send(t);
  }

  String _time(DateTime t) =>
      '${t.hour % 12 == 0 ? 12 : t.hour % 12}:${t.minute.toString().padLeft(2, '0')} ${t.hour < 12 ? 'AM' : 'PM'}';

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: appState,
      builder: (context, _) {
        if (appState.sharedText.isNotEmpty) {  // shared from another app: ready for your question
          _text.text = 'About this: ${appState.sharedText}\n\n';
          _text.selection = TextSelection.collapsed(offset: _text.text.length);
          appState.sharedText = '';
        }
        final msgs = appState.messages;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (_scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
        });
        return Column(children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(18, 14, 8, 6),
            child: Row(children: [
              const Text('Chat', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600)),
              const Spacer(),
              TextButton(onPressed: appState.clearConversation, child: const Text('New conversation')),
            ]),
          ),
          PictureProgress(making: appState.making),
          Expanded(
            child: msgs.isEmpty
                ? const Center(
                    child: Text('Messages with Morpheus show up here.', style: TextStyle(color: muted)))
                : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                    itemCount: msgs.length + (appState.thinking ? 1 : 0),
                    itemBuilder: (context, i) {
                      if (i == msgs.length) {
                        return const Padding(
                          padding: EdgeInsets.all(12),
                          child: Row(children: [OdieCharacter(face: 'thinking', size: 32), SizedBox(width: 8), Text('Morpheus is thinking…', style: TextStyle(color: muted))]),
                        );
                      }
                      final m = msgs[i];
                      final bubble = Container(
                        constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * (m.fromUser ? 0.78 : 0.7)),
                        margin: const EdgeInsets.symmetric(vertical: 5),
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                        decoration: BoxDecoration(
                          color: m.fromUser ? accent : panel,
                          border: m.fromUser ? null : Border.all(color: line),
                          borderRadius: m.fromUser
                              ? const BorderRadius.only(topLeft: Radius.circular(18), topRight: Radius.circular(18), bottomLeft: Radius.circular(18), bottomRight: Radius.circular(4))
                              : const BorderRadius.only(topLeft: Radius.circular(18), topRight: Radius.circular(18), bottomLeft: Radius.circular(4), bottomRight: Radius.circular(18)),
                        ),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          SelectableText(m.text, style: TextStyle(fontSize: 16, height: 1.4, color: m.fromUser ? onAccent : textColor)),
                          SearchResults(images: m.images, links: m.links),
                          const SizedBox(height: 4),
                          Text('${_time(m.time)}${m.tag.isEmpty ? '' : ' · ${m.tag}'}',
                              style: TextStyle(fontSize: 11, color: m.fromUser ? onAccent.withValues(alpha: .7) : muted)),
                        ]),
                      );
                      if (m.fromUser) return Align(alignment: Alignment.centerRight, child: bubble);
                      return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        const Padding(padding: EdgeInsets.only(top: 6, right: 8), child: OdieCharacter(face: 'happy', size: 32)),
                        Flexible(child: bubble),
                      ]);
                    },
                  ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(12, 6, 12, 12),
            child: Row(children: [
              Expanded(
                child: TextField(
                  controller: _text,
                  minLines: 1,
                  maxLines: 5,
                  textInputAction: TextInputAction.send,
                  onSubmitted: (_) => _send(),
                  decoration: InputDecoration(
                    hintText: 'Message Morpheus',
                    filled: true,
                    fillColor: panel,
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(999),
                        borderSide: const BorderSide(color: line)),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              IconButton.filled(
                tooltip: 'Send',
                onPressed: appState.thinking ? null : _send,
                icon: const Icon(Icons.arrow_upward),
              ),
            ]),
          ),
        ]);
      },
    );
  }
}
