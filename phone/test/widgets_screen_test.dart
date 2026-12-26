import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/main.dart';
import 'package:odie/odie_cloud.dart';
import 'package:odie/screens/widgets_screen.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('draws a widget Morpheus made as a round face, with the rest underneath', (tester) async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_token': 'T'});
    await appState.cloud.load();
    appState.widgets = [
      {
        'id': 'w1', 'title': 'Water', 'reset': 'daily',
        'blocks': [
          {'type': 'counter', 'label': 'Cups', 'step': 1, 'goal': 8, 'unit': 'cups'},
          {'type': 'check', 'label': 'Vitamins'},
          {'type': 'button', 'label': 'How am I doing?', 'ask': 'how is my water today'},
          {'type': 'live', 'label': 'Weather', 'ask': 'weather in Fresno', 'every_min': 180},
        ],
        'values': {'Cups': 3, 'Vitamins': true},
        'live': {'3': {'text': 'Sunny, 61°F', 'at': 0}},
      }
    ];
    final semantics = tester.ensureSemantics();
    await tester.binding.setSurfaceSize(const Size(420, 1400));
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: WidgetsScreen())));
    // The face: the first counter drawn big with its goal, like the round screen.
    expect(find.bySemanticsLabel('Water: 3 of 8 cups'), findsOneWidget);
    expect(find.text('3'), findsOneWidget);
    expect(find.text('of 8 cups'), findsOneWidget);
    expect(find.byTooltip('More Cups'), findsOneWidget);
    // Underneath: the rest of the widget and Remove.
    expect(tester.widget<CheckboxListTile>(find.byType(CheckboxListTile)).value, isTrue);
    expect(find.text('How am I doing?'), findsOneWidget);
    expect(find.text('Sunny, 61°F'), findsOneWidget);
    expect(find.byTooltip('Remove Water'), findsOneWidget);
    semantics.dispose();
  });

  test('the big part is the first counter, checklist or live answer', () {
    expect(heroIndex([{'type': 'text'}, {'type': 'button'}, {'type': 'check'}, {'type': 'counter'}]), 2);
    expect(heroIndex([{'type': 'text'}]), -1);
  });

  test('a tap goes to the Worker with the part and what to do', () async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_token': 'T'});
    late http.Request seen;
    final cloud = OdieCloud(client: MockClient((r) async {
      seen = r;
      return http.Response(jsonEncode({'widget': {'id': 'w1'}}), 200);
    }));
    await cloud.load();
    await cloud.widgetAct('w1', 0, 'inc');
    expect(seen.url.toString(), 'https://o.test/api/widgets/w1');
    expect(jsonDecode(seen.body), {'block': 0, 'op': 'inc'});
  });
}
