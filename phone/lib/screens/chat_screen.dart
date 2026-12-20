import 'package:flutter/material.dart';

import '../main.dart';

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
          Expanded(
            child: msgs.isEmpty
                ? const Center(
                    child: Text('Messages with Odie show up here.', style: TextStyle(color: muted)))
                : ListView.builder(
                    controller: _scroll,
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                    itemCount: msgs.length + (appState.thinking ? 1 : 0),
                    itemBuilder: (context, i) {
                      if (i == msgs.length) {
                        return const Padding(
                          padding: EdgeInsets.all(12),
                          child: Text('Odie is thinking…', style: TextStyle(color: muted)),
                        );
                      }
                      final m = msgs[i];
                      return Align(
                        alignment: m.fromUser ? Alignment.centerRight : Alignment.centerLeft,
                        child: Container(
                          constraints: BoxConstraints(maxWidth: MediaQuery.of(context).size.width * 0.8),
                          margin: const EdgeInsets.symmetric(vertical: 5),
                          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                          decoration: BoxDecoration(
                            color: m.fromUser ? const Color(0xFF1A2A44) : panel,
                            borderRadius: BorderRadius.circular(14),
                          ),
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            SelectableText(m.text, style: const TextStyle(fontSize: 15, height: 1.45)),
                            const SizedBox(height: 4),
                            Text('${m.fromUser ? 'You' : 'Odie'} · ${_time(m.time)}${m.tag.isEmpty ? '' : ' · ${m.tag}'}',
                                style: const TextStyle(fontSize: 11, color: muted)),
                          ]),
                        ),
                      );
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
                    hintText: 'Message Odie',
                    filled: true,
                    fillColor: panel,
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(16),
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
