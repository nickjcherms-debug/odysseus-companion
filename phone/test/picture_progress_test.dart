import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/odie_cloud.dart';
import 'package:odie/widgets/picture_progress.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<void> show(WidgetTester t, Map<String, dynamic>? making) =>
      t.pumpWidget(MaterialApp(home: Scaffold(body: PictureProgress(making: making))));

  testWidgets('shows each step, a moving bar while it works, and nothing otherwise', (tester) async {
    await show(tester, null);
    expect(find.byType(Card), findsNothing);
    await show(tester, {'kind': 'video', 'step': 'loading_wan', 'progress': 0});
    expect(find.text('Your video'), findsOneWidget);
    expect(find.text('Loading the video model'), findsOneWidget);
    expect(tester.widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator)).value, isNull);
    await show(tester, {'kind': 'image', 'step': 'rendering', 'progress': 0.45});
    expect(tester.widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator)).value, 0.45);
    await show(tester, {'kind': 'image', 'step': 'ready', 'progress': 1});
    expect(find.text('Ready on your PC'), findsOneWidget);
    expect(find.byType(LinearProgressIndicator), findsNothing);
    await show(tester, {'kind': 'image', 'step': 'something newer'});
    expect(find.byType(Card), findsNothing);
  });

  test('asks the Worker what is being made', () async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_token': 'T'});
    var body = {'now': null as Object?};
    final cloud = OdieCloud(client: MockClient((r) async => http.Response(jsonEncode(r.url.path == '/api/pictures/now' ? body : {}), 200)));
    await cloud.load();
    expect(await cloud.makingNow(), isNull);
    body = {'now': {'kind': 'image', 'step': 'rendering', 'progress': 0.5}};
    expect((await cloud.makingNow())!['step'], 'rendering');
  });
}
