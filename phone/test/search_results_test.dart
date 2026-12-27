import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:odie/app_state.dart';
import 'package:odie/widgets/search_results.dart';

void main() {
  test('pictures and links are kept with the message, and only https ones', () {
    final j = {'u': false, 't': 'Owls', 'at': '2026-12-26T20:00:00.000',
      'i': [{'thumb': 'https://t/1', 'url': 'https://p/1', 'title': 'Owl', 'by': 'Ann'}, {'url': 'javascript:alert(1)'}],
      'l': [{'title': 'Barn owl (Wikipedia)', 'url': 'https://en.wikipedia.org/wiki/Barn_owl'}, {'title': 'x', 'url': 'http://plain'}]};
    final m = ChatMessage.fromJson(j);
    expect(m.images.length, 1);
    expect(m.links.single['title'], 'Barn owl (Wikipedia)');
    expect(ChatMessage.fromJson(m.toJson()).images.single['by'], 'Ann');
    expect(ChatMessage.fromJson({'u': true, 't': 'hi', 'at': 'x'}).images, isEmpty);
  });

  testWidgets('shows the pictures and the links', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: SearchResults(
      images: [{'thumb': 'https://t/1', 'url': 'https://p/1', 'title': 'Owl', 'by': 'Ann'}],
      links: [{'title': 'Barn owl (Wikipedia)', 'url': 'https://en.wikipedia.org/wiki/Barn_owl'}],
    ))));
    expect(find.text('Barn owl (Wikipedia)'), findsOneWidget);
    expect(find.bySemanticsLabel('Picture: Owl, by Ann'), findsOneWidget);
    expect(find.textContaining('Openverse'), findsOneWidget);
  });
}
