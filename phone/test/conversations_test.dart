import 'package:flutter_test/flutter_test.dart';
import 'package:odie/app_state.dart';
import 'package:odie/conversations.dart';

ChatMessage m(bool u, String t, int min) => ChatMessage(u, t, DateTime(2026, 12, 27, 7, min));

void main() {
  test('list is newest first, skips empty chats, and survives a save', () {
    final list = Conversations();
    list.keep(Conversation('a', messages: [m(true, 'Plan my deck\nmore', 1), m(false, 'Sure', 2)]));
    list.keep(Conversation('empty'));
    list.keep(Conversation('b', messages: [m(true, 'Weather?', 5)], session: 's1'));
    expect(list.listed.map((c) => c.id), ['b', 'a']);
    expect(list.listed.last.title, 'Plan my deck');
    final again = Conversations()..load([...list.save(), 'not json']);
    expect(again.listed.map((c) => c.id), ['b', 'a']);
    expect(again.listed.first.session, 's1');
    expect(again.listed.last.messages.length, 2);
    again.remove('b');
    expect(again.listed.map((c) => c.id), ['a']);
  });

  test('keeps only the newest 100', () {
    final list = Conversations();
    for (var i = 0; i < 105; i++) {
      list.keep(Conversation('$i', messages: [ChatMessage(true, 'q$i', DateTime(2026, 1, 1).add(Duration(minutes: i)))]));
    }
    expect(list.listed.length, 100);
    expect(list.listed.last.id, '5');
  });
}
