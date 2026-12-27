import 'dart:convert';

import 'app_state.dart';

/// One saved chat, like a conversation in the Claude app's list.
class Conversation {
  Conversation(this.id, {List<ChatMessage>? messages, this.session}) : messages = messages ?? [];
  final String id;
  final List<ChatMessage> messages;
  String? session; // the Odysseus chat session on the PC, when chatting through it

  /// The first thing you asked, shortened.
  String get title {
    final first = messages.where((m) => m.fromUser).map((m) => m.text.trim()).firstOrNull ?? 'New conversation';
    final line = first.split('\n').first;
    return line.length > 60 ? '${line.substring(0, 57)}...' : line;
  }

  DateTime get updated => messages.isEmpty ? DateTime.fromMillisecondsSinceEpoch(0) : messages.last.time;

  Map<String, dynamic> toJson() => {
        'id': id,
        if (session != null) 's': session,
        'm': [for (final m in messages.length > maxMessages ? messages.sublist(messages.length - maxMessages) : messages) m.toJson()],
      };

  static Conversation fromJson(Map<String, dynamic> j) => Conversation('${j['id']}',
      session: j['s'] as String?,
      messages: [for (final m in (j['m'] as List? ?? const [])) ChatMessage.fromJson(Map<String, dynamic>.from(m as Map))]);

  static const maxMessages = 200;
}

/// The saved list, newest first. Empty conversations are never kept.
class Conversations {
  final List<Conversation> all = [];
  static const maxKept = 100;

  List<Conversation> get listed => [for (final c in all) if (c.messages.isNotEmpty) c]..sort((a, b) => b.updated.compareTo(a.updated));

  /// Puts [c] in the list (or keeps it there) and drops the oldest past [maxKept].
  void keep(Conversation c) {
    all.removeWhere((x) => x.id == c.id);
    if (c.messages.isNotEmpty) all.add(c);
    final sorted = listed;
    if (sorted.length > maxKept) all.removeWhere((x) => sorted.skip(maxKept).contains(x));
  }

  void remove(String id) => all.removeWhere((c) => c.id == id);

  List<String> save() => [for (final c in listed) jsonEncode(c.toJson())];

  void load(List<String> raw) {
    all.clear();
    for (final r in raw) {
      try {
        all.add(Conversation.fromJson(Map<String, dynamic>.from(jsonDecode(r) as Map)));
      } on Object {
        // one damaged conversation shouldn't lose the rest
      }
    }
  }
}
