import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/odie_cloud.dart';
import 'package:odie/screens/table_screen.dart';

Map<String, dynamic> player(String name, int life, {bool me = false}) =>
    {'name': name, 'color': '#ff4fa3', 'me': me, 'life': life, 'poison': 0, 'out': false, 'cmd': []};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://odie.example.workers.dev', 'odie_token': 'SESSION'}));

  testWidgets('shows the live game, sends a change, and lists past games', (tester) async {
    final sent = <Map<String, dynamic>>[];
    final cloud = OdieCloud(client: MockClient((r) async {
      final path = r.url.path;
      if (path == '/api/table/do') {
        sent.add(Map<String, dynamic>.from(jsonDecode(r.body) as Map));
        return http.Response('{"ok":true}', 200);
      }
      if (path == '/api/table') {
        return http.Response(jsonEncode({
          'code': 'ABCDEFGHIJ', 'seats': ['a', 'b', 'c', 'd'], 'base': 'https://odie.example.workers.dev',
          'state': {'id': 'aaaaaaaa', 'v': 3, 'mode': 'commander', 'round': 2, 'turn': 1, 'monarch': 2, 'initiative': -1, 'over': false, 'last': '',
            'log': ['Kat -6 (34)'], 'players': [player('Nick', 40, me: true), player('Kat', 34), player('Sam', 40), player('Alex', 21)]},
        }), 200);
      }
      if (path == '/api/playgroup') return http.Response('[{"name":"Nick","color":"#ff4fa3","me":true}]', 200);
      if (path == '/api/table/games') {
        return http.Response(jsonEncode([{'winner': 'Sam', 'minutes': 42, 'players': [{'name': 'Nick'}, {'name': 'Sam'}]}]), 200);
      }
      return http.Response('{}', 404);
    }));
    await cloud.load();
    await tester.pumpWidget(MaterialApp(home: TableScreen(cloud: cloud, refreshEvery: null)));
    await tester.pumpAndSettle();

    for (final n in ['Nick', 'Kat', 'Sam', 'Alex']) expect(find.text(n), findsOneWidget);
    expect(find.text('34'), findsOneWidget);
    expect(find.text('Round 2'), findsOneWidget);
    expect(find.textContaining('Monarch'), findsOneWidget);

    await tester.tap(find.text('Kat'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('−5').first);
    await tester.pumpAndSettle();
    expect(sent, [{'a': 'life', 'p': 1, 'n': -5}]);

    Navigator.of(tester.element(find.byType(BottomSheet))).pop();
    await tester.pumpAndSettle();
    await tester.tap(find.text('History'));
    await tester.pumpAndSettle();
    expect(find.text('Sam won'), findsOneWidget);
    expect(find.textContaining('42 min'), findsOneWidget);
  });
}
