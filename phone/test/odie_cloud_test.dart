import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:odie/odie_cloud.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() => FlutterSecureStorage.setMockInitialValues({
        'odie_url': 'https://odie.example.workers.dev',
        'odie_token': 'SESSION',
        'odie_email': 'me@example.com',
      }));

  test('asks with the session token and returns the reply', () async {
    late http.Request seen;
    final cloud = OdieCloud(client: MockClient((r) async {
      seen = r;
      return http.Response(jsonEncode({'face': 'happy', 'text': 'Hi!', 'brain': 'cloud'}), 200);
    }));
    await cloud.load();
    final r = await cloud.ask('hello');
    expect(r['text'], 'Hi!');
    expect(seen.url.toString(), 'https://odie.example.workers.dev/odie/ask');
    expect(seen.headers['Authorization'], 'Bearer SESSION');
    expect(jsonDecode(seen.body), {'text': 'hello', 'history': []});
  });

  test('a 401 signs the phone out', () async {
    final cloud = OdieCloud(client: MockClient((r) async => http.Response('{"error":"Sign in again"}', 401)));
    await cloud.load();
    await expectLater(cloud.me(), throwsA(isA<OdieCloudException>().having((e) => e.status, 'status', 401)));
    expect(cloud.signedIn, isFalse);
  });

  test("the Worker's error message is shown", () async {
    final cloud = OdieCloud(client: MockClient((r) async => http.Response('{"error":"That code isn\'t on any device right now"}', 404)));
    await cloud.load();
    await expectLater(cloud.linkDevice('ABC123'),
        throwsA(isA<OdieCloudException>().having((e) => e.message, 'message', contains("isn't on any device"))));
    expect(cloud.signedIn, isTrue);
  });

  test('sign-in needs an https Worker address', () async {
    final cloud = OdieCloud(client: MockClient((r) async => http.Response('{}', 200)));
    await cloud.setUrl('http://plain.example');
    await expectLater(cloud.signIn(), throwsA(isA<OdieCloudException>()));
  });

  test('a fresh install uses Morpheus\'s own Worker, with nothing to type', () async {
    FlutterSecureStorage.setMockInitialValues({});
    final cloud = OdieCloud(client: MockClient((r) async => http.Response('{}', 404)));
    await cloud.load();
    expect(cloud.url, defaultWorker);
    expect(cloud.signedIn, isFalse);
  });

  test('one stray 401 does not sign the phone out; a real one does', () async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_token': 'app_x', 'odie_email': 'me@example.com'});
    var known = true;
    final cloud = OdieCloud(client: MockClient((r) async {
      if (r.url.path == '/api/me') return http.Response(known ? '{"email":"me@example.com"}' : '{"error":"Sign in again"}', known ? 200 : 401);
      return http.Response('{"error":"Sign in again"}', 401);
    }));
    await cloud.load();
    await expectLater(cloud.usage(), throwsA(isA<OdieCloudException>()));
    expect(cloud.signedIn, isTrue, reason: '/api/me still knows this phone');
    known = false;
    await expectLater(cloud.usage(), throwsA(isA<OdieCloudException>()));
    expect(cloud.signedIn, isFalse);
  });

  test('finishes a sign-in that Android interrupted, once the app comes back', () async {
    final now = DateTime.now().millisecondsSinceEpoch;
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_pending': '${'v' * 40}|$now'});
    final cloud = OdieCloud(client: MockClient((r) async {
      expect(jsonDecode(r.body), {'verifier': 'v' * 40});
      return http.Response(jsonEncode({'token': 'NEW', 'email': 'me@example.com'}), 200);
    }));
    await cloud.load();
    expect(await cloud.resumeSignIn(), isTrue);
    expect(cloud.signedIn, isTrue);
    expect(await const FlutterSecureStorage().read(key: 'odie_pending'), isNull);
  });

  test('keeps waiting through a dropped connection while signing in', () async {
    FlutterSecureStorage.setMockInitialValues({'odie_url': 'https://o.test', 'odie_pending': '${'v' * 40}|${DateTime.now().millisecondsSinceEpoch}'});
    final cloud = OdieCloud(client: MockClient((r) async => throw Exception('offline')));
    await cloud.load();
    expect(await cloud.resumeSignIn(), isFalse);  // no throw: the next try can still finish it
  });
}
